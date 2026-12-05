"""ストア（Raw / Extracted / Material 文書）の読み書き。

レイアウト::

    <store>/
      raw/<sha256[:16]><ext>           原本のバイト列（内容アドレス）
      raw/<sha256[:16]>.meta.json      RawRecord
      extract/<raw_id>.json            抽出結果（ExtractionResult 相当）
      materials/<slug>/material.json   材料文書
      cache/robots/<host>.txt          robots.txt のキャッシュ

原本はハッシュで内容アドレス化する。同じ内容を再取得しても raw_id は変わらないため、
ネットワークなしで再処理・再テストできる。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

from matkit.errors import DataError
from matkit.models import RawRecord

DEFAULT_STORE = Path(".matkit")

_EXT_BY_CONTENT_TYPE = {
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ext_for_content_type(content_type: str | None) -> str:
    if not content_type:
        return ".bin"
    media = content_type.split(";", 1)[0].strip().lower()
    return _EXT_BY_CONTENT_TYPE.get(media, ".bin")


def ext_for_path(path: Path) -> str:
    suffix = path.suffix.lower()
    return suffix if suffix in {".html", ".htm", ".csv", ".json", ".pdf", ".txt"} else ".bin"


def slugify(text: str) -> str:
    """ファイル名に使える決定的なスラッグ。"""
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if slug:
        return slug
    # ASCII に落とせない名前（日本語など）は文字コードで代替し、衝突を避ける。
    return "m-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def dump_json(obj: Any) -> str:
    """決定的な JSON 文字列。datetime は ISO-8601 にする。"""
    return (
        json.dumps(
            obj,
            ensure_ascii=False,
            indent=2,
            default=_json_default,
            sort_keys=False,
        )
        + "\n"
    )


def _json_default(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat().replace("+00:00", "Z")
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    raise TypeError(f"not JSON serializable: {type(value)!r}")


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise DataError(f"file not found: {path}") from exc
    except OSError as exc:
        raise DataError(f"cannot read {path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise DataError(f"invalid JSON in {path}: {exc}") from exc


class Store:
    """ファイルシステム上のストア。"""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    # --- パス ---
    @property
    def raw_dir(self) -> Path:
        return self.root / "raw"

    @property
    def extract_dir(self) -> Path:
        return self.root / "extract"

    @property
    def materials_dir(self) -> Path:
        return self.root / "materials"

    @property
    def documents_dir(self) -> Path:
        """材料文書の置き場（GUI が一覧する。`--out` の出力先にも使える）。"""
        return self.root / "documents"

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    def ensure(self) -> None:
        for path in (
            self.raw_dir,
            self.extract_dir,
            self.materials_dir,
            self.documents_dir,
            self.cache_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    # --- Raw ---
    @staticmethod
    def raw_id_for(sha256: str) -> str:
        return f"raw-{sha256[:16]}"

    def save_raw(
        self,
        data: bytes,
        record: RawRecord,
        *,
        ext: str,
    ) -> tuple[RawRecord, bool]:
        """原本とメタデータを保存する。既存なら書き換えない（冪等）。

        戻り値は (レコード, 新規作成かどうか)。
        """
        self.ensure()
        sha = sha256_bytes(data)
        if sha != record.sha256:
            raise DataError(
                f"raw sha256 mismatch: record={record.sha256} bytes={sha}",
                hint="RawRecord は実際のバイト列から作ること",
            )
        raw_id = self.raw_id_for(sha)
        record.raw_id = raw_id
        data_path = self.raw_dir / f"{raw_id}{ext}"
        meta_path = self.raw_dir / f"{raw_id}.meta.json"
        record.path = str(data_path.relative_to(self.root))
        created = not data_path.exists()
        if created:
            atomic_write_bytes(data_path, data)
        atomic_write_text(meta_path, dump_json(record.model_dump(mode="json")))
        return record, created

    def raw_meta_path(self, raw_id: str) -> Path:
        return self.raw_dir / f"{raw_id}.meta.json"

    def get_raw(self, raw_id: str) -> RawRecord:
        path = self.raw_meta_path(raw_id)
        if not path.exists():
            raise DataError(
                f"raw not found: {raw_id}",
                hint="`matkit inspect --store` で保存済み raw を確認できる",
            )
        return RawRecord.model_validate(load_json(path))

    def read_raw_bytes(self, record: RawRecord) -> bytes:
        path = self.root / record.path
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise DataError(f"cannot read raw bytes {path}: {exc}") from exc
        if sha256_bytes(data) != record.sha256:
            raise DataError(
                f"raw bytes were modified: {path}",
                hint="ハッシュが一致しない原本は使わない。再取得すること。",
            )
        return data

    def list_raws(self) -> list[RawRecord]:
        if not self.raw_dir.exists():
            return []
        records = []
        for path in sorted(self.raw_dir.glob("*.meta.json")):
            records.append(RawRecord.model_validate(load_json(path)))
        return records

    def find_raw(self, selector: str) -> RawRecord:
        """raw_id / sha256 の前方一致 / 保存済みファイルパスから RawRecord を探す。"""
        selector = selector.strip()
        for record in self.list_raws():
            if selector in {record.raw_id, record.sha256}:
                return record
        candidates = [
            record
            for record in self.list_raws()
            if record.raw_id.startswith(selector) or record.sha256.startswith(selector)
        ]
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            names = ", ".join(c.raw_id for c in candidates[:5])
            raise DataError(f"ambiguous raw selector {selector!r}: {names}")
        raise DataError(f"raw not found: {selector}")

    def find_raw_by_url(self, url: str) -> RawRecord | None:
        matches = [r for r in self.list_raws() if r.url == url]
        if not matches:
            return None
        return max(matches, key=lambda r: r.retrieved_at)

    # --- 抽出結果 ---
    def save_extraction(self, raw_id: str, payload: dict[str, Any]) -> Path:
        path = self.extract_dir / f"{raw_id}.json"
        atomic_write_text(path, dump_json(payload))
        return path

    # --- 材料文書 ---
    def material_path(self, material_key: str) -> Path:
        return self.materials_dir / slugify(material_key) / "material.json"

    def save_material(self, material_key: str, payload: dict[str, Any]) -> Path:
        path = self.material_path(material_key)
        atomic_write_text(path, dump_json(payload))
        return path

    # --- ローカルの収集元記録（取得は有効化しない） ---
    @property
    def local_sources_path(self) -> Path:
        return self.root / "sources.local.json"

    def read_local_sources(self) -> dict[str, Any]:
        """保存済みの記録を返す。壊れていても例外にせず、読めない理由を返す。"""
        from matkit.local_sources import LocalSourceFile

        path = self.local_sources_path
        if not path.exists():
            return {"schema_version": LocalSourceFile().schema_version, "sources": []}
        try:
            payload = load_json(path)
        except (OSError, ValueError, DataError) as exc:
            return {
                "schema_version": LocalSourceFile().schema_version,
                "sources": [],
                "unreadable": f"cannot read {path.name}: {exc}",
            }
        try:
            parsed = LocalSourceFile.model_validate(payload)
        except ValueError as exc:
            return {
                "schema_version": LocalSourceFile().schema_version,
                "sources": [],
                "unreadable": f"unsupported or invalid {path.name}: {exc}",
            }
        return parsed.model_dump(mode="json")

    def write_local_sources(self, payload: dict[str, Any]) -> Path:
        from matkit.local_sources import LocalSourceFile

        parsed = LocalSourceFile.model_validate(payload)
        path = self.local_sources_path
        atomic_write_text(path, dump_json(parsed.model_dump(mode="json")))
        return path

    # --- Run（エージェント実行） ---
    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / slugify(run_id)

    def run_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "run.json"

    def events_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "events.jsonl"

    # --- バッチ ---
    @property
    def acquisitions_dir(self) -> Path:
        """取得イベントの記録（原本ごとの JSONL。内容アドレスとは別の履歴）。"""
        return self.root / "acquisitions"

    @property
    def reviews_dir(self) -> Path:
        """原本照合・用途別採用の記録（追記のみの JSONL）。"""
        return self.root / "reviews"

    @property
    def batches_dir(self) -> Path:
        return self.root / "batches"

    def batch_dir(self, batch_id: str) -> Path:
        return self.batches_dir / slugify(batch_id)

    # --- 調査プロファイル ---
    @property
    def studies_dir(self) -> Path:
        return self.root / "studies"

    def profile_path(self, profile_id: str) -> Path:
        return self.studies_dir / slugify(profile_id) / "profile.json"

    def list_profiles(self) -> list[dict[str, Any]]:
        """保存済みプロファイルの生 JSON（未対応版も含めて返し、呼び出し側で判定する）。"""
        if not self.studies_dir.exists():
            return []
        profiles = []
        for path in sorted(self.studies_dir.glob("*/profile.json")):
            try:
                payload = load_json(path)
            except (OSError, ValueError, DataError):
                profiles.append({"profile_id": path.parent.name, "unreadable": True})
                continue
            if isinstance(payload, dict):
                payload = dict(payload)
                payload.setdefault("profile_id", path.parent.name)
                profiles.append(payload)
        return profiles

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        path = self.profile_path(profile_id)
        if not path.exists():
            return None
        payload = load_json(path)
        if not isinstance(payload, dict):
            raise DataError(f"profile is not a JSON object: {path}")
        return payload

    def save_profile(self, payload: dict[str, Any]) -> Path:
        """プロファイルをアトミックに書き込む。既存ファイルの版は呼び出し側が確認する。"""
        profile_id = str(payload.get("profile_id", ""))
        if not profile_id:
            raise DataError("profile_id is required")
        path = self.profile_path(profile_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, dump_json(payload))
        return path

    # --- キャッシュ ---
    def cache_path(self, *parts: str) -> Path:
        path = self.cache_dir.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
