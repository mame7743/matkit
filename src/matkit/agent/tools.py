"""エージェントが呼べるツール（A0 の範囲）。

ツールは「分類（read / write / network / external / human）」を持ち、実行可否は
Run のポリシーで決まる（`docs/12 §4–5`）。ツールの実装は既存の core 関数を呼ぶだけで、
抽出・正規化・検証のロジックをここに書かない。
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from matkit.acquisitions import record_acquisition
from matkit.agent.models import NetworkPolicy, ToolCategory
from matkit.config import Settings, source_definitions
from matkit.documents import (
    document_from_extraction,
    load_document,
    material_from_raw,
    save_document,
)
from matkit.errors import DataError, MatkitError, UsageError
from matkit.extract import extract
from matkit.models import License, MaterialDocument, RawRecord, utc_now
from matkit.normalize import normalize_document
from matkit.sources import FetchOptions, get_source, source_block_reason
from matkit.store import dump_json, ext_for_path, sha256_bytes
from matkit.unit_cli import UnitBridge
from matkit.workspace import Workspace


class ToolError(MatkitError):
    """ツール固有の失敗（Run のアクションに `code` として残す）。"""

    code = "tool_error"
    exit_code = 3


class UnitUnavailable(ToolError):
    code = "unit_unavailable"


def _bridge(ctx: ToolContext) -> UnitBridge:
    """`unit` を用意する。見つからない・古い場合は `unit_unavailable` として返す。"""
    try:
        return UnitBridge.discover(ctx.settings.unit_binary)
    except MatkitError as exc:
        raise UnitUnavailable(exc.message, hint=exc.hint) from exc


@dataclass
class ToolContext:
    """ツール実行に必要なもの（Run の状態は持たない）。"""

    settings: Settings
    workspace: Workspace
    documents_dir: Path

    # --- 補助 ---
    @property
    def store(self):  # noqa: ANN201 - Store を循環 import しないため
        return self.settings.store

    def document_path(self, document: MaterialDocument) -> Path | None:
        """文書 ID から、ストア内の実ファイルを返す（外は None）。"""
        for entry in self.workspace.documents():
            if entry.document is document or entry.id == document.material.key:
                path = entry.path
            else:
                continue
            if self._inside_store(path):
                return path
        return None

    def _inside_store(self, path: Path) -> bool:
        store = self.store
        resolved = path.resolve()
        for root in (store.documents_dir, store.materials_dir):
            if root.resolve() in resolved.parents:
                return True
        return False

    def find_entry(self, doc_id: str):  # noqa: ANN201 - DocumentEntry
        return self.workspace.find_document(doc_id)

    def save_document(self, document: MaterialDocument, path: Path) -> None:
        if not self._inside_store(path):
            raise ToolError(
                "document is outside the store; the run only writes inside the store",
                hint="文書は store/documents/ に置く（matkit extract --out で作成できる）",
            )
        save_document(document, path)


def _tool_sources_list(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    items = []
    for source_id, definition in sorted(source_definitions().items()):
        status = str(definition.get("status", "adopted"))
        items.append(
            {
                "id": source_id,
                "name": definition.get("name"),
                "status": status,
                "fetch_enabled": status == "adopted",
                "block_reason": source_block_reason(source_id),
                "coverage": definition.get("coverage"),
            }
        )
    return {"sources": items}


def _tool_documents_list(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    documents = []
    for entry in ctx.workspace.documents():
        summary = entry.summary()
        summary.pop("report", None)
        documents.append(summary)
    return {"documents": documents}


def _tool_documents_get(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    doc_id = _require(arguments, "doc_id")
    return ctx.workspace.document_payload(doc_id)


def _tool_extract(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    raw_id = arguments.get("raw_id")
    path = arguments.get("path")
    material = arguments.get("material")
    if bool(raw_id) == bool(path):
        raise ToolError(
            "extract requires exactly one of raw_id or path",
            hint="保存済み原本は raw_id、手元のファイルは path を指定する",
        )

    if raw_id:
        record = ctx.store.get_raw(str(raw_id))
        data = ctx.store.read_raw_bytes(record)
    else:
        source_path = Path(str(path)).expanduser()
        if not source_path.is_file():
            raise ToolError(f"file not found: {source_path}", hint="path を確認する")
        data = source_path.read_bytes()
        record = RawRecord(
            raw_id="",
            sha256=sha256_bytes(data),
            path="",
            byte_size=len(data),
            content_type=_content_type_for(source_path),
            source_id="file",
            source_label="Local file",
            url=str(source_path),
            retrieved_at=utc_now(),
            license=License(id=str(arguments.get("license") or "unknown")),
        )
        record, _ = ctx.store.save_raw(data, record, ext=ext_for_path(source_path))
        record_acquisition(ctx.settings, record, access_method="local_file")

    if material:
        from matkit.config import resolve_material

        entry = resolve_material(str(material))
        if entry is None:
            raise ToolError(
                f"unknown material: {material}", hint="matkit catalog で材料キーを確認する"
            )
        from matkit.models import MaterialInfo

        info = MaterialInfo(
            name=str(entry.get("name")),
            key=str(entry.get("key")),
            aliases=[str(alias) for alias in entry.get("aliases", [])],
        )
    else:
        info = material_from_raw(record)

    outcome = extract(record, data, info)
    document = document_from_extraction(record, outcome, info)
    target = ctx.documents_dir / f"{record.raw_id}-{document.material.key or 'material'}.json"
    ctx.save_document(document, target)
    ctx.store.save_extraction(
        record.raw_id,
        {
            "raw_id": record.raw_id,
            "extractor": outcome.extractor,
            "notes": outcome.notes,
            "document": document.model_dump(mode="json"),
        },
    )
    return {
        "raw_id": record.raw_id,
        "path": str(target),
        "extractor": outcome.extractor,
        "properties": len(document.properties),
        "correlations": len(document.correlations),
        "notes": list(document.notes),
    }


def _content_type_for(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".html": "text/html",
        ".htm": "text/html",
        ".csv": "text/csv",
    }.get(suffix, "application/octet-stream")


def _tool_documents_normalize(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    doc_id = _require(arguments, "doc_id")
    entry = ctx.find_entry(doc_id)
    if entry.document is None:
        raise ToolError(entry.error or "document is unreadable")
    document = entry.document
    bridge = _bridge(ctx)
    normalize_document(document, bridge)
    ctx.save_document(document, entry.path)
    normalized = sum(1 for record in document.properties if record.normalized)
    failed = sum(1 for record in document.properties if record.normalization_error)
    return {
        "doc_id": entry.id,
        "path": str(entry.path),
        "normalized": normalized,
        "errors": failed,
        "unit_catalog_sha256": bridge.tool_info().catalog_sha256,
    }


def _tool_documents_evaluate(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    """相関式（曲線フィット）から指定温度の値を計算し、導出値として追加する。"""
    from matkit.correlate import evaluate_document

    doc_id = _require(arguments, "doc_id")
    temperatures = [str(item) for item in arguments.get("temperatures") or []]
    if not temperatures:
        raise ToolError("temperatures must not be empty", hint="例: ['300', '20°C']")
    entry = ctx.find_entry(doc_id)
    if entry.document is None:
        raise ToolError(entry.error or "document is unreadable")
    document = entry.document
    if not document.correlations:
        raise ToolError("this document has no correlations")
    bridge = UnitBridge.discover(ctx.settings.unit_binary)
    added, messages = evaluate_document(document, bridge, temperatures=temperatures)
    document.properties.extend(added)
    document.notes.append(f"evaluated {len(added)} value(s) at {', '.join(temperatures)}")
    for message in messages:
        document.notes.append(f"not evaluated: {message}")
    ctx.save_document(document, entry.path)
    return {
        "doc_id": entry.id,
        "path": str(entry.path),
        "added": len(added),
        "not_evaluated": messages,
        "temperatures": temperatures,
    }


def _tool_documents_check(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    doc_id = _require(arguments, "doc_id")
    entry = ctx.find_entry(doc_id)
    if entry.document is None:
        raise ToolError(entry.error or "document is unreadable")
    document = entry.document
    bridge = _bridge(ctx)
    from matkit.validate import check_document

    check_document(document, bridge.property_table())
    ctx.save_document(document, entry.path)
    report = document.report
    return {
        "doc_id": entry.id,
        "path": str(entry.path),
        "errors": report.errors if report else None,
        "warnings": report.warnings if report else None,
        "codes": sorted({issue.code for issue in (report.issues if report else [])}),
    }


_VALUE_BASIS_OF = {"correlation": "calculated"}


def _tool_library_summary(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    """要求物性ごとの「値の件数」を数える。

    **Coverage（未取得／候補／検証済み／採用済み）は判定しない。** ここで返すのは件数だけで、
    要求への適合を意味しない（`docs/09` の状態機械は A2）。
    """
    requirements = [str(item) for item in arguments.get("requirements") or []]
    allowed = {str(item) for item in arguments.get("allowed_value_basis") or []}
    rows = []
    for key in requirements:
        total = 0
        basis_counts: dict[str, int] = {}
        per_document: list[dict[str, Any]] = []
        for entry in ctx.workspace.documents():
            document = entry.document
            if document is None:
                continue
            matched = 0
            for record in document.properties:
                if record.property != key:
                    continue
                born = "calculated" if record.derivation else "measured"
                total += 1
                matched += 1
                basis_counts[born] = basis_counts.get(born, 0) + 1
            if matched:
                per_document.append({"path": str(entry.path), "values": matched})
        if allowed:
            matching = sum(count for born, count in basis_counts.items() if born in allowed)
        else:
            matching = total
        rows.append(
            {
                "property": key,
                "values": total,
                "matching_value_basis": matching,
                "basis_counts": basis_counts,
                "documents": per_document,
            }
        )
    return {
        "requirements": rows,
        "allowed_value_basis": sorted(allowed),
        "coverage_states": None,
        "note": "件数のみ。Coverage（適合判定）は未実装",
    }


def _tool_note_add(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    text = str(arguments.get("text") or "").strip()
    if not text:
        raise ToolError("note text must not be empty")
    return {"text": text}


def _tool_report_write(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    """Run ディレクトリへ report.json / report.md を書く（Export ではない）。"""
    payload = arguments.get("payload")
    if not isinstance(payload, dict):
        raise ToolError("report payload must be an object")
    out_dir = Path(str(arguments["_run_dir"]))
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    json_path.write_text(dump_json(payload), encoding="utf-8")
    md_path.write_text(_render_report_markdown(payload), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def _render_report_markdown(payload: dict[str, Any]) -> str:
    lines = [f"# 調査結果案: {payload.get('profile_id', '—')}", ""]
    goal = payload.get("goal") or {}
    lines.append(f"- 材料: {goal.get('material_key') or '—'}")
    lines.append(f"- 要求物性: {', '.join(goal.get('requirements') or []) or '—'}")
    lines.append(f"- 許容する値種別: {', '.join(goal.get('allowed_value_basis') or []) or '—'}")
    lines.append(f"- 実行: {payload.get('run_id')}（エージェント: {payload.get('agent')}）")
    lines.append("")
    lines.append("## 要求物性ごとの件数")
    lines.append("")
    lines.append("| 物性 | 値 | 許容種別に一致 | 内訳 |")
    lines.append("| --- | --- | --- | --- |")
    for row in payload.get("summary", {}).get("requirements", []):
        counts = ", ".join(f"{k}: {v}" for k, v in (row.get("basis_counts") or {}).items()) or "—"
        lines.append(
            f"| {row.get('property')} | {row.get('values')} | "
            f"{row.get('matching_value_basis')} | {counts} |"
        )
    lines.append("")
    lines.append("## 資料")
    lines.append("")
    for document in payload.get("documents", []):
        lines.append(
            f"- `{document.get('path')}`: {document.get('properties')} 値 / "
            f"{document.get('correlations')} 相関式、検査 {document.get('errors')} error / "
            f"{document.get('warnings')} warning"
        )
    lines.append("")
    lines.append("## 制限")
    lines.append("")
    for limit in payload.get("limits", []):
        lines.append(f"- {limit}")
    lines.append("")
    return "\n".join(lines)


def _tool_fetch(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    """宣言済み（adopted）の収集元からだけ取得する。実行可否はエンジンが判定する。"""
    source_id = _require(arguments, "source_id")
    adapter = get_source(source_id, ctx.settings)  # 未採用なら UsageError
    fetched = adapter.fetch(
        FetchOptions(
            material=arguments.get("material"),
            url=arguments.get("url"),
            label=arguments.get("label"),
        )
    )
    ext = ext_for_path(Path(fetched.url or "")) if fetched.url else ".bin"
    if ext == ".bin":
        from matkit.store import ext_for_content_type

        ext = ext_for_content_type(fetched.content_type)
    record = RawRecord(
        raw_id="",
        sha256=sha256_bytes(fetched.data),
        path="",
        byte_size=len(fetched.data),
        content_type=fetched.content_type,
        source_id=fetched.source_id,
        source_label=fetched.source_label,
        url=fetched.url,
        retrieved_at=utc_now(),
        license=fetched.license,
        notes=list(fetched.notes),
    )
    saved, created = ctx.store.save_raw(fetched.data, record, ext=ext)
    record_acquisition(ctx.settings, saved, access_method="network")
    return {"raw_id": saved.raw_id, "created": created, "url": saved.url}


def _require(arguments: dict[str, Any], key: str) -> str:
    value = arguments.get(key)
    if not value:
        raise ToolError(f"missing required argument: {key}")
    return str(value)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    category: ToolCategory
    handler: Callable[[ToolContext, dict[str, Any]], dict[str, Any]]
    needs_network: bool = False


TOOLS: dict[str, Tool] = {
    tool.name: tool
    for tool in (
        Tool("sources.list", "宣言済みの収集元と取得可否", "read", _tool_sources_list),
        Tool("documents.list", "保存済みの材料文書", "read", _tool_documents_list),
        Tool("documents.get", "材料文書 1 件（根拠つき）", "read", _tool_documents_get),
        Tool(
            "extract",
            "原本またはローカルファイルから物性値を抽出（store/documents に書く）",
            "write",
            _tool_extract,
        ),
        Tool(
            "normalize",
            "`unit` で正規化（store 内の文書のみ）",
            "write",
            _tool_documents_normalize,
        ),
        Tool(
            "evaluate",
            "相関式から指定温度の値を計算（導出値として追加）",
            "write",
            _tool_documents_evaluate,
        ),
        Tool("check", "スキーマ・次元・妥当性を検査", "write", _tool_documents_check),
        Tool(
            "library.summary",
            "要求物性ごとの値の件数（Coverage は判定しない）",
            "read",
            _tool_library_summary,
        ),
        Tool("note.add", "Run にメモを残す", "write", _tool_note_add),
        Tool("report.write", "Run ディレクトリに結果案を書く", "write", _tool_report_write),
        Tool(
            "fetch",
            "宣言済み収集元から原本を取得（ポリシーで制限）",
            "network",
            _tool_fetch,
            needs_network=True,
        ),
    )
}


def tool_names() -> list[str]:
    return sorted(TOOLS)


def policy_denial(
    tool: Tool,
    *,
    network: NetworkPolicy,
    fetch_budget: int,
    fetches_used: int,
) -> dict[str, str] | None:
    """ポリシー上このツールを実行できない理由を返す（許可なら None）。"""
    if tool.category == "human":
        return {"code": "human_only", "message": f"{tool.name} は人が実行する"}
    if tool.category == "external":
        return {"code": "approval_required", "message": f"{tool.name} は人の承認が必要"}
    if tool.needs_network:
        if network == "deny":
            return {
                "code": "network_denied",
                "message": "この Run はネットワーク取得を許可していない",
            }
        if fetches_used >= fetch_budget:
            return {
                "code": "budget_exhausted",
                "message": f"取得の上限（{fetch_budget} 回）に達した",
            }
    return None


__all__ = [
    "TOOLS",
    "Tool",
    "ToolContext",
    "ToolError",
    "UnitUnavailable",
    "policy_denial",
    "tool_names",
]


def _unused() -> None:  # pragma: no cover - import 保持（将来の PDF/Excel ツール用）
    _ = (shutil, load_document, DataError, UsageError)
