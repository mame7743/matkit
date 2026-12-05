"""UI 非依存のワークスペース（Qt / Python API 共通）。

`matkit.qt`（デスクトップ）と将来のエージェント UI は、この層だけを通してデータを
読み書きする。ここに置くのは「保存済みデータの読み取り」「プロファイルとローカル記録の
検証付き保存」「`unit` の能力確認」で、取得・抽出・採用判定は行わない。
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from matkit import __version__
from matkit.config import Settings
from matkit.documents import load_document
from matkit.errors import DataError, MatkitError
from matkit.inventory import (
    REQUIRED_PROPERTIES,
    agent_inventory,
    material_inventory,
    source_inventory,
)
from matkit.local_sources import validate_record
from matkit.models import SCHEMA_VERSION, MaterialDocument
from matkit.profiles import StudyProfile
from matkit.store import dump_json, sha256_bytes
from matkit.unit_cli import UnitBridge

ENVELOPE_VERSION = "0.1.0"


class WorkspaceError(Exception):
    """UI へそのまま出せるエラー。`code` は語彙、`status` は Web 用の HTTP 相当。"""

    def __init__(self, code: str, message: str, hint: str | None = None, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status = status


def validation_message(exc: Exception) -> str:
    """pydantic の検証エラーを、画面に出せる日本語 1 行にまとめる。

    pydantic の骨組み（`1 validation error for …`、`Value error, `、
    `[type=…, input_value=…]`）は落とし、`ValueError` に書いた文言だけを残す。
    """
    lines = [
        line.strip()
        for line in str(exc).splitlines()
        if line.strip() and not line.strip().startswith("For further information")
    ]
    if not lines:
        return str(exc)
    text = " ".join(dict.fromkeys(lines))
    if "Value error, " in text:
        text = text.split("Value error, ", 1)[1]
    text = re.sub(r"\s*\[type=[^\]]*\]", "", text).strip()
    return text if len(text) <= 400 else text[:397] + "..."


@dataclass
class DocumentEntry:
    """一覧に出す材料文書。読めない場合も理由を残して隠さない。"""

    id: str
    path: Path
    explicit: bool
    document: MaterialDocument | None = None
    error: str | None = None
    sha256: str | None = None

    @property
    def material_label(self) -> str:
        if self.document is None:
            return "（読めない文書）"
        material = self.document.material
        grade = f" {material.grade}" if material.grade else ""
        return f"{material.name}{grade}"

    def summary(self) -> dict[str, Any]:
        document = self.document
        return {
            "id": self.id,
            "path": str(self.path),
            "explicit": self.explicit,
            "sha256": self.sha256,
            "error": self.error,
            "material": document.material.model_dump(mode="json") if document else None,
            "properties": len(document.properties) if document else 0,
            "correlations": len(document.correlations) if document else 0,
            "updated_at": document.updated_at.isoformat() if document else None,
            "report": (
                document.report.model_dump(mode="json") if document and document.report else None
            ),
        }


@dataclass
class Workspace:
    """保存済みデータへの読み書き。UI ごとの状態（選択・表示）は持たない。"""

    settings: Settings
    documents_paths: list[Path] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # --- 基本情報 ---
    def meta(self) -> dict[str, Any]:
        return {
            "app_version": __version__,
            "envelope_version": ENVELOPE_VERSION,
            "document_schema_version": SCHEMA_VERSION,
            "store_root": str(self.settings.store_root),
            "offline": self.settings.offline,
            "network": "disabled",
            "network_note": "GUI は取得・送信を行わない（設定の offline とは別）",
            "gui_scope": "browse-and-settings",
            "coverage": {
                "implemented": True,
                "cli": "matkit coverage",
                "note": (
                    "Coverage は `matkit coverage` で算定できる。"
                    "この画面では表示せず、比較・採用記録は未実装"
                ),
            },
        }

    # --- 文書 ---
    def candidate_paths(self) -> list[Path]:
        paths = [Path(path).expanduser().resolve() for path in self.documents_paths]
        store = self.settings.store
        for folder, pattern in (
            (store.materials_dir, "*/material.json"),
            (store.documents_dir, "*.json"),
        ):
            if folder.exists():
                paths.extend(sorted(path.resolve() for path in folder.glob(pattern)))
        seen: set[Path] = set()
        unique: list[Path] = []
        for path in paths:
            if path not in seen:
                seen.add(path)
                unique.append(path)
        return unique

    def documents(self) -> list[DocumentEntry]:
        explicit = {Path(path).expanduser().resolve() for path in self.documents_paths}
        entries: list[DocumentEntry] = []
        for path in self.candidate_paths():
            entry = DocumentEntry(
                id="doc-" + sha256_bytes(str(path).encode())[:12],
                path=path,
                explicit=path in explicit,
            )
            try:
                data = path.read_bytes()
            except OSError as exc:
                entry.error = f"cannot read document: {exc}"
                entries.append(entry)
                continue
            entry.sha256 = sha256_bytes(data)
            try:
                entry.document = load_document(path)
            except MatkitError as exc:
                entry.error = exc.message
            entries.append(entry)
        return entries

    def find_document(self, entry_id: str) -> DocumentEntry:
        for entry in self.documents():
            if entry.id == entry_id:
                return entry
        raise WorkspaceError("document_not_found", "その文書は開けません", status=404)

    def document_payload(self, entry_id: str) -> dict[str, Any]:
        entry = self.find_document(entry_id)
        if entry.document is None:
            raise WorkspaceError("document_unreadable", entry.error or "文書を読めない", status=422)
        return {
            "path": str(entry.path),
            "sha256": entry.sha256,
            "document": entry.document.model_dump(mode="json"),
            "raws": self.raw_availability(entry.document),
            "read_only": True,
        }

    def raw_availability(self, document: MaterialDocument) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for reference in document.raws:
            path = self.settings.store.raw_meta_path(reference.raw_id)
            result[reference.raw_id] = {
                "present": path.exists(),
                "license": reference.license.model_dump(mode="json"),
                "url": reference.url,
                "retrieved_at": reference.retrieved_at.isoformat(),
                "sha256": reference.sha256,
                "note": "原本の全文表示は未実装（メタデータのみ）",
            }
        return result

    # --- 集計 ---
    def _loaded(self) -> list[tuple[str, str, MaterialDocument]]:
        return [
            (entry.id, str(entry.path), entry.document)
            for entry in self.documents()
            if entry.document is not None
        ]

    def materials(self) -> dict[str, Any]:
        profiles = []
        for payload in self.settings.store.list_profiles():
            try:
                profiles.append(StudyProfile.model_validate(payload).model_dump(mode="json"))
            except ValueError:
                continue
        loaded = [(entry_id, path, document) for entry_id, path, document in self._loaded()]
        return {
            "materials": material_inventory(loaded, profiles),
            "documents": [entry.summary() for entry in self.documents()],
            "required_properties": list(REQUIRED_PROPERTIES),
            "note": "件数は抽出・評価の結果であり、要求への適合判定（Coverage）ではない",
        }

    def sources(self) -> dict[str, Any]:
        local = self.settings.store.read_local_sources()
        return {
            "declared": source_inventory(),
            "local": local.get("sources", []),
            "local_unreadable": local.get("unreadable"),
            "local_note": (
                "ローカル記録は候補の書き留めであり、取得・保存の許可ではない。"
                "matkit fetch --source は同梱の宣言だけを使う"
            ),
        }

    def agents(self) -> dict[str, Any]:
        return agent_inventory(list(self._loaded()))

    # --- 環境 ---
    def settings_view(self) -> dict[str, Any]:
        settings = self.settings
        return {
            "store_root": str(settings.store_root),
            "offline": settings.offline,
            "contact": settings.contact,
            "unit_binary": settings.unit_binary,
            "timeout_s": settings.timeout_s,
            "sources": {
                "store": settings.store_origin,
                "offline": settings.offline_origin,
                "unit": "環境変数 MATKIT_UNIT" if settings.unit_binary else "PATH から自動",
                "contact": "環境変数 MATKIT_CONTACT" if settings.contact else "未設定",
            },
            "editable": False,
            "note": (
                "環境設定の変更は未実装（CLI の環境変数と引数で指定する）。"
                "GUI 自体は取得・送信を行わないため、offline の設定に関係なく通信しない"
            ),
        }

    def unit_check(self) -> dict[str, Any]:
        try:
            bridge = UnitBridge.discover(self.settings.unit_binary)
            properties = bridge.probe()
        except MatkitError as exc:
            return {
                "ok": False,
                "error": {"code": exc.code, "message": exc.message, "hint": exc.hint},
            }
        return {
            "ok": True,
            "path": bridge.binary,
            "properties": properties,
            "catalog_sha256": sha256_bytes(dump_json(properties).encode()),
        }

    # --- ローカル記録 ---
    def save_local_source(self, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise WorkspaceError("invalid_source", "JSON オブジェクトを送る")
        try:
            record = validate_record(body)
        except ValueError as exc:
            raise WorkspaceError("invalid_source", validation_message(exc)) from None
        with self._lock:
            current = self.settings.store.read_local_sources()
            if current.get("unreadable"):
                raise WorkspaceError(
                    "local_sources_unreadable",
                    current["unreadable"],
                    hint="sources.local.json を確認するか退避してから保存する",
                    status=409,
                )
            records = [item for item in current.get("sources", []) if item.get("id") != record.id]
            records.append(record.model_dump(mode="json"))
            path = self.settings.store.write_local_sources(
                {"schema_version": current.get("schema_version"), "sources": records}
            )
        return {
            "source": record.model_dump(mode="json"),
            "path": str(path),
            "note": "記録しただけ。取得は有効化されない",
        }

    def delete_local_source(self, source_id: str) -> dict[str, Any]:
        with self._lock:
            current = self.settings.store.read_local_sources()
            if current.get("unreadable"):
                raise WorkspaceError("local_sources_unreadable", current["unreadable"], status=409)
            records = [item for item in current.get("sources", []) if item.get("id") != source_id]
            if len(records) == len(current.get("sources", [])):
                raise WorkspaceError("source_not_found", "その記録は無い", status=404)
            path = self.settings.store.write_local_sources(
                {"schema_version": current.get("schema_version"), "sources": records}
            )
        return {"removed": source_id, "path": str(path)}

    # --- プロファイル ---
    def profiles(self) -> list[dict[str, Any]]:
        entries = []
        for payload in self.settings.store.list_profiles():
            try:
                profile = StudyProfile.model_validate(payload)
            except ValueError as exc:
                entries.append(
                    {
                        "profile_id": payload.get("profile_id"),
                        "invalid": True,
                        "error": validation_message(exc),
                    }
                )
                continue
            entries.append(
                {
                    "profile_id": profile.profile_id,
                    "title": profile.title,
                    "revision": profile.revision,
                    "material": profile.material.model_dump(mode="json"),
                    "requirements": len(profile.requirements),
                    "invalid": False,
                }
            )
        return entries

    def profile(self, profile_id: str) -> dict[str, Any]:
        try:
            payload = self.settings.store.get_profile(profile_id)
        except DataError as exc:
            raise WorkspaceError(
                "profile_unreadable",
                f"プロファイルを読めない: {exc.message}",
                hint="ファイルを確認するか退避してから作り直す",
                status=422,
            ) from None
        if payload is None:
            raise WorkspaceError("profile_not_found", "プロファイルがありません", status=404)
        return payload

    def save_profile(self, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise WorkspaceError("invalid_profile", "JSON オブジェクトを送る")
        try:
            profile = StudyProfile.model_validate(body)
        except ValueError as exc:
            raise WorkspaceError("invalid_profile", validation_message(exc)) from None
        with self._lock:
            try:
                existing = self.settings.store.get_profile(profile.profile_id)
            except DataError as exc:
                raise WorkspaceError(
                    "profile_unreadable",
                    f"保存済みプロファイルを読めないため上書きしない: {exc.message}",
                    hint="ファイルを確認するか退避してから保存する",
                    status=409,
                ) from None
            if existing is None:
                if profile.revision != 1:
                    raise WorkspaceError(
                        "revision_conflict",
                        "新規プロファイルの revision は 1 にする",
                        hint="画面を再読み込みして作り直す",
                        status=409,
                    )
            else:
                try:
                    current = StudyProfile.model_validate(existing)
                except ValueError:
                    raise WorkspaceError(
                        "profile_version_unsupported",
                        "保存済みプロファイルが未対応の版のため上書きしない",
                        hint="ファイルを確認するか、別の profile_id で作成する",
                        status=409,
                    ) from None
                if profile.revision != current.revision + 1:
                    raise WorkspaceError(
                        "revision_conflict",
                        f"revision {profile.revision} では保存できない（現在 {current.revision}）",
                        hint="画面を再読み込みして最新版から編集する",
                        status=409,
                    )
            path = self.settings.store.save_profile(profile.model_dump(mode="json"))
        return {"profile": profile.model_dump(mode="json"), "path": str(path)}
