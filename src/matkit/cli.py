"""CLI（Typer）。CLI ファーストの入口で、Python API からも同じ関数を使える。

すべてのコマンドは
- `--json` で JSON エンベロープ（`ok`, `data`, `warnings`, `errors`）を返す
- 終了コードで結果を区別する（`matkit.errors` 参照）
- `-` を指定すると標準入力から文書を読む
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, NoReturn

import typer

from matkit import __version__
from matkit.acquisitions import list_acquisitions, record_acquisition
from matkit.agent import list_runs, load_run, recompute_status
from matkit.agent.batch import (
    build_plan,
    digest_markdown,
    execute_plan,
    list_batches,
    load_batch,
    save_batch,
)
from matkit.agent.run import RunEngine
from matkit.agent.scripted import run as run_scripted
from matkit.config import (
    Settings,
    adopted_source_ids,
    catalog_materials,
    dump_bundled,
    material_links,
    resolve_material,
    source_definitions,
)
from matkit.correlate import evaluate_document
from matkit.coverage import build_coverage
from matkit.documents import (
    canonical_citation,
    document_from_extraction,
    load_document,
    material_from_raw,
    merge_documents,
    save_document,
)
from matkit.errors import (
    EXIT_DATA,
    EXIT_EXTRACT,
    EXIT_INVALID,
    EXIT_OK,
    EXIT_SOURCE,
    EXIT_TOOL,
    EXIT_USAGE,
    DataError,
    MatkitError,
    UsageError,
)
from matkit.extract import extract
from matkit.library import build_export, export_markdown, query_observations
from matkit.models import (
    License,
    MaterialDocument,
    MaterialInfo,
    RawRecord,
    RawRequest,
    utc_now,
)
from matkit.normalize import normalize_document
from matkit.render import render_coverage, render_document, render_raw, render_search
from matkit.review import (
    list_decisions,
    list_verifications,
    record_decision,
    record_verification,
)
from matkit.sources import (
    FetchOptions,
    SearchHit,
    all_sources,
    declared_sources,
    get_source,
    resolve_source_id,
)
from matkit.store import ext_for_content_type, ext_for_path, sha256_bytes
from matkit.unit_cli import UnitBridge
from matkit.validate import check_document
from matkit.workspace import Workspace

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="材料物性値の収集・抽出・正規化・検証ツール（CLI と Python API）",
)

SCHEMA_VERSION = "0.1.0"

STORE_OPTION = typer.Option(None, "--store", help="ストアのディレクトリ（既定: .matkit）")
JSON_OPTION = typer.Option(False, "--json", help="JSON で出力する")


# --- 共通ユーティリティ ---------------------------------------------------


def _settings(store: str | None, offline: bool = False) -> Settings:
    return Settings.from_env(
        store_root=Path(store) if store else None,
        offline=True if offline else None,
    )


def _envelope(
    command: str,
    data: Any = None,
    *,
    warnings: list[dict[str, str]] | None = None,
    ok: bool = True,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "command": command,
        "ok": ok,
        "data": data,
        "warnings": warnings or [],
        "errors": [],
    }


def _print_json(payload: dict[str, Any]) -> None:
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


def _die(command: str, exc: MatkitError, json_out: bool) -> NoReturn:
    if json_out:
        _print_json(
            {
                "schema_version": SCHEMA_VERSION,
                "command": command,
                "ok": False,
                "data": None,
                "warnings": [],
                "errors": [exc.to_dict()],
            }
        )
    else:
        typer.echo(f"matkit: {exc.message}", err=True)
        if exc.hint:
            typer.echo(f"hint: {exc.hint}", err=True)
    raise typer.Exit(exc.exit_code)


def _report_warnings(document: MaterialDocument) -> list[dict[str, str]]:
    if document.report is None:
        return []
    return [
        {"code": issue.code, "message": issue.message}
        for issue in document.report.issues
        if issue.severity in {"warning", "info"}
    ]


def _load_document_target(target: str) -> MaterialDocument:
    if target == "-":
        try:
            payload = json.load(sys.stdin)
        except json.JSONDecodeError as exc:
            raise DataError(f"stdin is not valid JSON: {exc}") from exc
        return MaterialDocument.model_validate(payload)
    path = Path(target)
    if not path.exists():
        raise DataError(f"document not found: {target}")
    return load_document(path)


def _write_document(
    document: MaterialDocument,
    *,
    target: str,
    out: str | None,
    in_place: bool,
) -> Path | None:
    if in_place:
        if target == "-":
            raise UsageError("--in-place cannot be used with stdin", hint="--out を指定する")
        return save_document(document, target)
    if out and out not in {"-"}:
        return save_document(document, out)
    return None


def _emit_document(
    command: str,
    document: MaterialDocument,
    *,
    target: str,
    out: str | None,
    in_place: bool,
    json_out: bool,
    show_provenance: bool = False,
) -> None:
    written = _write_document(document, target=target, out=out, in_place=in_place)
    if json_out:
        _print_json(
            _envelope(
                command,
                {
                    "document": document.model_dump(mode="json"),
                    "written": str(written) if written else None,
                },
                warnings=_report_warnings(document),
            )
        )
        return
    typer.echo(render_document(document, show_provenance=show_provenance))
    if written is not None:
        typer.echo(f"\nwrote {written}")


def _material_info(name: str, record: RawRecord) -> MaterialInfo:
    entry = resolve_material(name)
    if entry is not None:
        return MaterialInfo(
            name=str(entry.get("name")),
            key=str(entry.get("key")),
            aliases=[str(alias) for alias in entry.get("aliases", [])],
            symbol=entry.get("symbol"),
            notes=[str(note) for note in entry.get("notes", [])],
        )
    info = material_from_raw(record)
    info.name = name
    info.notes.append(f"material name was given on the command line as {name!r}")
    return info


def _raw_from_document(document, *, sha256: str) -> RawRecord:
    return RawRecord(
        raw_id="",
        sha256=sha256,
        path="",
        byte_size=len(document.data),
        content_type=document.content_type,
        source_id=document.source_id,
        source_label=document.source_label,
        record=document.record,
        url=document.url,
        retrieved_at=document.retrieved_at,
        http_status=document.http_status,
        license=document.license,
        access=document.access,
        request=document.request or RawRequest(),
        material_key=document.material_key,
        material_hint=document.material_hint,
        notes=document.notes,
    )


# --- コマンド -------------------------------------------------------------


@app.callback(invoke_without_command=True)
def main_callback(
    version: bool = typer.Option(False, "--version", help="バージョンを表示して終了する"),
) -> None:
    if version:
        typer.echo(f"matkit {__version__} (schema {SCHEMA_VERSION})")
        raise typer.Exit(EXIT_OK)


@app.command("sources")
def sources_command(
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """利用可能な収集元と、その利用条件・ライセンス・対象範囲を表示する。"""
    try:
        settings = _settings(store)
        sources = [source.describe() for source in all_sources(settings)]
        declared = declared_sources()
        materials = [
            {
                "key": material.get("key"),
                "name": material.get("name"),
                "aliases": material.get("aliases", []),
                "links": material_links(material),
            }
            for material in catalog_materials()
        ]
        if json_out:
            _print_json(
                _envelope(
                    "sources",
                    {
                        "sources": sources,
                        "declared": [
                            {
                                "id": definition.get("id"),
                                "name": definition.get("name"),
                                "status": definition.get("status", "adopted"),
                                "coverage": definition.get("coverage"),
                                "decision": definition.get("decision"),
                                "requirements": definition.get("requirements"),
                            }
                            for definition in declared
                        ],
                        "materials": materials,
                    },
                )
            )
            raise typer.Exit(EXIT_OK)
        for source in sources:
            network = "network" if source["requires_network"] else "offline"
            typer.echo(f"{source['id']:<10} {source['name']}  [{network}]")
            typer.echo(f"{'':<10} kind : {source['kind']}")
            typer.echo(f"{'':<10} lic  : {source['license']['id']}")
            typer.echo(f"{'':<10} cover: {source['coverage']}")
            for note in source["access"].get("notes", []):
                typer.echo(f"{'':<10} note : {note}")
        typer.echo("\nNot adopted (判定と根拠)")
        for definition in declared:
            status = definition.get("status", "adopted")
            if status == "adopted":
                continue
            decision = definition.get("decision") or {}
            typer.echo(f"{definition['id']:<16} {definition.get('name')}  [{status}]")
            typer.echo(f"{'':<16} verdict: {decision.get('verdict')}")
            for reason in decision.get("reasons", []):
                typer.echo(f"{'':<16} reason : {reason}")
            for evidence in decision.get("evidence", []):
                typer.echo(f"{'':<16} proof  : {evidence}")
            requirements = definition.get("requirements") or {}
            if requirements.get("env"):
                typer.echo(f"{'':<16} needs  : {', '.join(requirements['env'])}")

        typer.echo("\nCatalog")
        for material in materials:
            urls = ", ".join(str(link.get("url")) for link in material["links"])
            typer.echo(f"  {material['key']:<12} {material['name']:<12} {urls}")
        raise typer.Exit(EXIT_OK)
    except MatkitError as exc:
        _die("sources", exc, json_out)


@app.command("search")
def search_command(
    query: str = typer.Argument(..., help="材料名・材料規格・物性値名"),
    source: list[str] | None = typer.Option(None, "--source", help="収集元を限定する（複数可）"),
    limit: int = typer.Option(20, "--limit", help="収集元ごとの最大件数"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """材料データの収集先を検索する（宣言済みカタログの検索）。"""
    try:
        settings = _settings(store)
        ids = source or adopted_source_ids()
        hits: list[SearchHit] = []
        for source_id in ids:
            adapter = get_source(source_id, settings)
            hits.extend(adapter.search(query, limit=limit))
        if json_out:
            _print_json(
                _envelope(
                    "search",
                    {
                        "query": query,
                        "hits": [
                            {
                                "source_id": hit.source_id,
                                "material_key": hit.material_key,
                                "material_name": hit.material_name,
                                "url": hit.url,
                                "record": hit.record,
                                "kind": hit.kind,
                                "note": hit.note,
                                "license": hit.license_id,
                                "requires_network": hit.requires_network,
                                "verified": hit.verified,
                            }
                            for hit in hits
                        ],
                    },
                )
            )
            raise typer.Exit(EXIT_OK)
        typer.echo(render_search(hits))
        raise typer.Exit(EXIT_OK)
    except MatkitError as exc:
        _die("search", exc, json_out)


@app.command("fetch")
def fetch_command(
    source: str | None = typer.Option(None, "--source", help="収集元 ID（matkit sources）"),
    material: str | None = typer.Option(None, "--material", help="材料名・別名（例: Cu）"),
    url: str | None = typer.Option(None, "--url", help="取得する URL（--source url / file）"),
    license_id: str | None = typer.Option(None, "--license", help="原本のライセンス ID"),
    license_url: str | None = typer.Option(None, "--license-url"),
    source_url: str | None = typer.Option(None, "--source-url", help="元資料の URL（file 用）"),
    label: str | None = typer.Option(None, "--label", help="収集元の表示名"),
    json_out: bool = JSON_OPTION,
    offline: bool = typer.Option(False, "--offline", help="ネットワークを使わず保存済み原本を使う"),
    store: str | None = STORE_OPTION,
) -> None:
    """原本を取得し、ハッシュ・出典・ライセンスとともに保存する。"""
    try:
        settings = _settings(store, offline)
        source_id = resolve_source_id(settings, source_id=source, url=url)
        adapter = get_source(source_id, settings)
        fetched = adapter.fetch(
            FetchOptions(
                material=material,
                url=url,
                license_id=license_id,
                license_url=license_url,
                source_url=source_url,
                label=label,
            )
        )
        ext = ext_for_content_type(fetched.content_type)
        if ext == ".bin" and fetched.url:
            ext = ext_for_path(Path(fetched.url))
        record = _raw_from_document(fetched, sha256=sha256_bytes(fetched.data))
        record, created = settings.store.save_raw(fetched.data, record, ext=ext)
        record_acquisition(settings, record, access_method="network")
        if json_out:
            _print_json(
                _envelope(
                    "fetch",
                    {"raw": record.model_dump(mode="json"), "created": created},
                    warnings=[]
                    if created
                    else [{"code": "raw_reused", "message": "identical bytes were already stored"}],
                )
            )
            raise typer.Exit(EXIT_OK)
        typer.echo(render_raw(record))
        if not created:
            typer.echo(
                "note       : identical bytes were already stored (raw_id is content addressed)"
            )
        typer.echo(f"next       : matkit extract {record.raw_id} --out material.json")
        raise typer.Exit(EXIT_OK)
    except MatkitError as exc:
        _die("fetch", exc, json_out)


@app.command("extract")
def extract_command(
    target: str = typer.Argument(..., help="保存済み raw_id、または HTML/CSV ファイルのパス"),
    material: str | None = typer.Option(
        None, "--material", help="材料名（カタログの別名でもよい）"
    ),
    source: str | None = typer.Option(None, "--source", help="ファイル取り込み時の収集元 ID"),
    license_id: str | None = typer.Option(None, "--license"),
    license_url: str | None = typer.Option(None, "--license-url"),
    source_url: str | None = typer.Option(None, "--source-url"),
    label: str | None = typer.Option(None, "--label"),
    out: str | None = typer.Option(None, "--out", help="文書の書き出し先（- で標準出力）"),
    merge: str | None = typer.Option(None, "--merge", help="既存の材料文書に統合する"),
    in_place: bool = typer.Option(False, "--in-place", help="--merge の文書を上書きする"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """原本から物性値を抽出する（定型データのみ。LLM は使わない）。"""
    try:
        settings = _settings(store)
        record, data = _resolve_extract_target(
            target,
            settings=settings,
            material=material,
            source=source,
            license_id=license_id,
            license_url=license_url,
            source_url=source_url,
            label=label,
        )
        material_info = (
            material_from_raw(record) if material is None else _material_info(material, record)
        )
        outcome = extract(record, data, material_info)
        document = document_from_extraction(record, outcome, material_info)
        settings.store.save_extraction(
            record.raw_id,
            {
                "raw_id": record.raw_id,
                "extractor": outcome.extractor,
                "notes": outcome.notes,
                "document": document.model_dump(mode="json"),
            },
        )
        written: Path | None = None
        if merge:
            document = merge_documents(load_document(Path(merge)), document)
        if in_place:
            if not merge:
                raise UsageError("--in-place requires --merge", hint="--out を指定する")
            written = save_document(document, merge)
        elif out and out not in {"-"}:
            written = save_document(document, out)
        if json_out:
            _print_json(
                _envelope(
                    "extract",
                    {
                        "document": document.model_dump(mode="json"),
                        "written": str(written) if written else None,
                    },
                )
            )
            raise typer.Exit(EXIT_OK)
        typer.echo(render_document(document, show_provenance=False))
        if written is not None:
            typer.echo(f"\nwrote {written}")
        if document.correlations and not document.properties:
            typer.echo("next       : matkit evaluate <document> --temperature 300 --in-place")
        else:
            typer.echo("next       : matkit normalize <document> --in-place")
        raise typer.Exit(EXIT_OK)
    except MatkitError as exc:
        _die("extract", exc, json_out)


def _resolve_extract_target(
    target: str,
    *,
    settings: Settings,
    material: str | None,
    source: str | None,
    license_id: str | None,
    license_url: str | None,
    source_url: str | None,
    label: str | None,
) -> tuple[RawRecord, bytes]:
    store = settings.store
    stored = None
    try:
        stored = store.find_raw(target)
    except DataError:
        stored = None
    if stored is not None:
        # 見つかったが読めない（改変・欠落）場合は、黙って別の解釈に落とさない。
        return stored, store.read_raw_bytes(stored)
    path = Path(target)
    if not path.exists():
        raise DataError(
            f"{target} is neither a stored raw nor an existing file",
            hint="`matkit fetch` で取得するか、HTML/CSV ファイルのパスを指定する",
        )
    # 手元のファイルは必ず file 収集元で読む（ネットワークに出ない）。
    # --source を指定した場合は「利用者がその収集元の資料だと宣言した」ものとして扱い、
    # 宣言済みのライセンスと表示名を来歴に使う。
    adapter = get_source("file", settings)
    fetched = adapter.fetch(
        FetchOptions(
            material=material,
            url=str(path),
            license_id=license_id,
            license_url=license_url,
            source_url=source_url,
            label=label,
        )
    )
    if source and source != "file":
        definition = source_definitions().get(source)
        if definition is None:
            raise UsageError(
                f"unknown source: {source}",
                hint=f"利用可能な収集元: {', '.join(sorted(source_definitions()))}",
            )
        fetched.source_id = source
        fetched.source_label = label or str(definition.get("name", source))
        if not license_id:
            fetched.license = License.model_validate(definition.get("license", {}))
        fetched.notes.append(
            f"content was read from a local file; the source identity {source!r} "
            "was declared on the command line"
        )
    record = _raw_from_document(fetched, sha256=sha256_bytes(fetched.data))
    record, _ = store.save_raw(fetched.data, record, ext=ext_for_path(path))
    record_acquisition(settings, record, access_method="local_file")
    return record, fetched.data


@app.command("normalize")
def normalize_command(
    target: str = typer.Argument(..., help="材料文書のパス（- で標準入力）"),
    to_unit: str | None = typer.Option(None, "--to-unit", help="出力単位（例: N/mm^2, t/mm^3）"),
    out: str | None = typer.Option(None, "--out"),
    in_place: bool = typer.Option(False, "--in-place"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """物性値を `unit` で正規化する（変換前の値も残す）。"""
    try:
        settings = _settings(store)
        document = _load_document_target(target)
        bridge = UnitBridge.discover(settings.unit_binary, timeout_s=settings.timeout_s)
        normalize_document(document, bridge, to_unit=to_unit)
        _emit_document(
            "normalize",
            document,
            target=target,
            out=out,
            in_place=in_place,
            json_out=json_out,
        )
        raise typer.Exit(EXIT_OK)
    except MatkitError as exc:
        _die("normalize", exc, json_out)


@app.command("evaluate")
def evaluate_command(
    target: str = typer.Argument(..., help="相関式を含む材料文書のパス（- で標準入力）"),
    temperature: list[str] = typer.Option(
        ..., "--temperature", "-t", help="評価温度（300 / 300K / 20°C。複数回指定可）"
    ),
    property: list[str] | None = typer.Option(
        None, "--property", help="物性キーで絞り込む（thermal_conductivity など）"
    ),
    out: str | None = typer.Option(None, "--out"),
    in_place: bool = typer.Option(False, "--in-place"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """相関式（曲線フィット）から指定温度の物性値を計算する（導出値）。"""
    try:
        settings = _settings(store)
        document = _load_document_target(target)
        bridge = UnitBridge.discover(settings.unit_binary, timeout_s=settings.timeout_s)
        records, messages = evaluate_document(
            document,
            bridge,
            temperatures=list(temperature),
            properties=list(property) if property else None,
        )
        existing = {record.id for record in document.properties}
        document.properties.extend(record for record in records if record.id not in existing)
        for message in messages:
            note = f"evaluation skipped: {message}"
            if note not in document.notes:
                document.notes.append(note)
        document.updated_at = utc_now()
        _emit_document(
            "evaluate",
            document,
            target=target,
            out=out,
            in_place=in_place,
            json_out=json_out,
        )
        raise typer.Exit(EXIT_OK)
    except MatkitError as exc:
        _die("evaluate", exc, json_out)


@app.command("check")
def check_command(
    target: str = typer.Argument(..., help="材料文書のパス（- で標準入力）"),
    strict: bool = typer.Option(False, "--strict", help="warning も失敗として扱う"),
    out: str | None = typer.Option(None, "--out"),
    in_place: bool = typer.Option(False, "--in-place"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """スキーマ・次元・数値・妥当性・出典・条件を検証する。"""
    try:
        settings = _settings(store)
        document = _load_document_target(target)
        bridge = UnitBridge.discover(settings.unit_binary, timeout_s=settings.timeout_s)
        check_document(document, bridge.property_table(), strict=strict)
        _emit_document(
            "check",
            document,
            target=target,
            out=out,
            in_place=in_place,
            json_out=json_out,
        )
        report = document.report
        failed = bool(report and (report.errors or (strict and report.warnings)))
        raise typer.Exit(EXIT_INVALID if failed else EXIT_OK)
    except MatkitError as exc:
        _die("check", exc, json_out)


@app.command("inspect")
def inspect_command(
    target: str = typer.Argument(..., help="材料文書のパス、または raw_id（- で標準入力）"),
    raw: bool = typer.Option(False, "--raw", help="抽出箇所と出典を表示する"),
    list_store: bool = typer.Option(False, "--list-store", help="ストア内の raw 一覧も表示する"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """保存したデータ・原本・出典・抽出結果・検証結果を確認する。"""
    try:
        settings = _settings(store)
        stored = settings.store.list_raws() if list_store else None
        document: MaterialDocument | None = None
        raw_record: RawRecord | None = None
        if not list_store or target != "-":
            try:
                raw_record = settings.store.find_raw(target)
            except DataError:
                raw_record = None
        if raw_record is not None and not list_store:
            if json_out:
                _print_json(_envelope("inspect", {"raw": raw_record.model_dump(mode="json")}))
                raise typer.Exit(EXIT_OK)
            typer.echo(render_raw(raw_record))
            typer.echo(
                f"citation   : {raw_record.source_label} - {raw_record.url or raw_record.record}"
            )
            raise typer.Exit(EXIT_OK)
        if raw_record is None:
            document = _load_document_target(target)
        payload: dict[str, Any] = {}
        if document is not None:
            payload["document"] = document.model_dump(mode="json")
            payload["citation"] = canonical_citation(document)
        if stored is not None:
            payload["raws"] = [record.model_dump(mode="json") for record in stored]
        if json_out:
            _print_json(
                _envelope(
                    "inspect",
                    payload,
                    warnings=_report_warnings(document) if document is not None else [],
                )
            )
            raise typer.Exit(EXIT_OK)
        if document is not None:
            # render_document は report があれば検証結果も含めて表示する。
            typer.echo(render_document(document, show_provenance=raw))
            typer.echo(f"\nCitation\n  {canonical_citation(document)}")
        if stored is not None:
            typer.echo("\nStored raws")
            for record in stored:
                typer.echo(
                    f"  {record.raw_id}  {record.source_id:<10} "
                    f"{record.url or record.record or '-'}  {record.byte_size}B"
                )
        raise typer.Exit(EXIT_OK)
    except MatkitError as exc:
        _die("inspect", exc, json_out)


@app.command("catalog")
def catalog_command(
    json_out: bool = typer.Option(True, "--json/--text", help="出力形式を選ぶ"),
) -> None:
    """同梱カタログ（材料と取得先）を表示する。"""
    if json_out:
        typer.echo(dump_bundled("catalog.json"), nl=False)
        raise typer.Exit(EXIT_OK)
    for material in catalog_materials():
        typer.echo(f"{material.get('key')}: {material.get('name')}")
        for link in material.get("links", []):
            typer.echo(f"  - {link.get('source')}: {link.get('url')}")
    raise typer.Exit(EXIT_OK)


@app.command("unit-properties")
def unit_properties_command(
    json_out: bool = typer.Option(True, "--json/--text", help="出力形式を選ぶ"),
    store: str | None = STORE_OPTION,
) -> None:
    """`unit` が知っている物性キーを表示する（正規化できる物性はこれで決まる）。"""
    try:
        settings = _settings(store)
        bridge = UnitBridge.discover(settings.unit_binary, timeout_s=settings.timeout_s)
        table = bridge.probe()
        if json_out:
            _print_json(
                _envelope(
                    "unit-properties",
                    {"tool": bridge.tool_info().model_dump(), "properties": table},
                )
            )
            raise typer.Exit(EXIT_OK)
        for entry in table:
            typer.echo(
                f"{entry['key']:<26} {entry['name']:<34} {entry['dimension']:<16} {entry['unit']}"
            )
        raise typer.Exit(EXIT_OK)
    except MatkitError as exc:
        _die("unit-properties", exc, json_out)


@app.command("qt")
def qt_command(
    document: list[str] = typer.Option(
        None, "--document", help="表示する材料文書（複数指定可。既定はストアの documents/）"
    ),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """Qt デスクトップ GUI を起動する（読み取り専用・オフライン）。"""
    try:
        from matkit.qt import INSTALL_HINT, require_pyside6

        require_pyside6()
        settings = _settings(store)
        paths = [Path(item).expanduser() for item in (document or [])]
        for path in paths:
            if not path.is_file():
                raise DataError(
                    f"document not found: {path}",
                    hint="--document に材料文書を指定する",
                )
    except MatkitError as exc:
        _die("qt", exc, json_out)

    if json_out:
        _print_json(
            _envelope(
                "qt",
                {
                    "toolkit": "PySide6",
                    "store": str(settings.store_root),
                    "documents": [str(path) for path in paths],
                    "scope": "browse-and-settings",
                    "note": f"GUI を起動する（{INSTALL_HINT}）。Agent からは CLI の JSON を使う",
                },
            )
        )

    from matkit.qt.app import run

    code = run(settings, paths)
    raise typer.Exit(code)


run_app = typer.Typer(add_completion=False, help="エージェント実行（Run）の開始・確認")
app.add_typer(run_app, name="run")


@run_app.command("start")
def run_start(
    profile: str = typer.Option(
        ..., "--profile", help="調査プロファイル ID（matkit qt の調査設定）"
    ),
    network: str = typer.Option(
        "deny",
        "--network",
        help="deny（ネットワークを使わない） / adopted-only（宣言済みの収集元だけ）",
    ),
    budget_fetches: int = typer.Option(0, "--budget-fetches", help="取得の上限回数"),
    report_approval: str = typer.Option(
        "auto",
        "--report-approval",
        help="auto（そのまま完了） / human（結果案の確認待ちにする）",
    ),
    run_id: str | None = typer.Option(None, "--run-id", help="Run ID（省略時は日時から生成）"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """調査プロファイルから Run を作り、内蔵エージェントで実行する。"""
    try:
        if network not in {"deny", "adopted-only"}:
            raise UsageError(
                f"unknown network policy: {network}",
                hint="--network deny か --network adopted-only",
            )
        settings = _settings(store)
        engine = RunEngine.create(
            settings,
            profile_id=profile,
            network="deny" if network == "deny" else "adopted_only",
            budget_fetches=budget_fetches,
            run_id=run_id,
            report_approval=report_approval,
        )
        run_scripted(engine)
        run = engine.run
    except MatkitError as exc:
        _die("run start", exc, json_out)

    payload = {
        "run": run.summary(),
        "events": len(engine.events()),
        "report": run.artifacts.get("json"),
    }
    if json_out:
        _print_json(
            _envelope(
                "run start",
                payload,
                warnings=[{"code": "run_failed", "message": run.error["message"]}]
                if run.status == "failed" and run.error
                else [],
            )
        )
    else:
        typer.echo(_render_run(run))
        if run.artifacts.get("json"):
            typer.echo(f"report     : {run.artifacts['json']}")
    raise typer.Exit(_run_exit_code(run))


@run_app.command("decide")
def run_decide(
    run_id: str = typer.Argument(..., help="Run ID"),
    approve: bool = typer.Option(False, "--approve", help="承認して完了する"),
    reject: bool = typer.Option(False, "--reject", help="却下して中止する"),
    reason: str = typer.Option(..., "--reason", help="判断の理由（必須）"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """承認待ちの Run に、人の判断を記録する（採用の判断ではない）。"""
    try:
        if approve == reject:
            raise UsageError("--approve か --reject のどちらかを指定する")
        settings = _settings(store)
        engine = RunEngine.load(settings, run_id)
        run = engine.resolve_approval(approve, reason=reason)
    except MatkitError as exc:
        _die("run decide", exc, json_out)

    payload = {"run": run.summary()}
    if json_out:
        _print_json(_envelope("run decide", payload))
    else:
        typer.echo(_render_run(run))
        typer.echo(f"decision   : {run.decisions[-1].verdict} — {run.decisions[-1].reason}")
    raise typer.Exit(_run_exit_code(run))


@run_app.command("status")
def run_status(
    run_id: str = typer.Argument(..., help="Run ID"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """Run の状態とステップを表示する。"""
    try:
        settings = _settings(store)
        run = load_run(settings, run_id)
        engine = RunEngine.load(settings, run_id)
        events = engine.events()
    except MatkitError as exc:
        _die("run status", exc, json_out)

    if json_out:
        _print_json(
            _envelope(
                "run status",
                {
                    "run": run.summary(),
                    "recomputed_status": recompute_status(events),
                    "events": len(events),
                },
            )
        )
    else:
        typer.echo(_render_run(run))
        typer.echo(
            f"steps      : {len(run.steps)} / actions: {len(run.actions)} / events: {len(events)}"
        )
    raise typer.Exit(EXIT_OK)


@run_app.command("list")
def run_list(json_out: bool = JSON_OPTION, store: str | None = STORE_OPTION) -> None:
    """保存済みの Run を新しい順に表示する。"""
    try:
        settings = _settings(store)
        runs = list_runs(settings)
    except MatkitError as exc:
        _die("run list", exc, json_out)
    if json_out:
        _print_json(
            _envelope(
                "run list",
                {
                    "runs": [
                        {
                            "run_id": run.run_id,
                            "status": run.status,
                            "profile_id": run.goal.profile_id,
                            "created_at": run.created_at.isoformat(),
                        }
                        for run in runs
                    ]
                },
            )
        )
    else:
        for run in runs:
            typer.echo(
                f"{run.created_at.isoformat()}  {run.status:<10}  "
                f"{run.run_id}  ({run.goal.profile_id})"
            )
        if not runs:
            typer.echo("Run はまだ無い（matkit run start --profile <id>）")
    raise typer.Exit(EXIT_OK)


@run_app.command("events")
def run_events(
    run_id: str = typer.Argument(..., help="Run ID"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """イベント（追記ログ）を表示する。"""
    try:
        settings = _settings(store)
        engine = RunEngine.load(settings, run_id)
        events = engine.events()
    except MatkitError as exc:
        _die("run events", exc, json_out)
    if json_out:
        _print_json(_envelope("run events", {"events": events}))
    else:
        for event in events:
            data = event.get("data") or {}
            extra = data.get("tool") or data.get("step") or data.get("status") or ""
            typer.echo(f"{event['seq']:>3}  {event['at']}  {event['type']:<18} {extra}")
    raise typer.Exit(EXIT_OK)


def _render_run(run) -> str:
    lines = [
        f"run        : {run.run_id}",
        f"status     : {run.status}",
        f"profile    : {run.goal.profile_id} (revision {run.goal.profile_revision})",
        f"material   : {run.goal.material_key or '—'}",
        f"network    : {run.goal.policy.network} / fetches {run.goal.policy.budget.fetches}",
        f"agent      : {run.agent.name} ({run.agent.kind})",
    ]
    for step in run.steps:
        lines.append(f"  [{step.status:<10}] {step.id} {step.title}")
        if step.detail:
            lines.append(f"               {step.detail}")
    for action in run.actions:
        if action.status != "succeeded":
            error = action.error or {}
            lines.append(
                f"  ! {action.id} {action.tool}: {error.get('code')} {error.get('message')}"
            )
    return "\n".join(lines)


def _run_exit_code(run) -> int:
    if run.status == "succeeded":
        return EXIT_OK
    if run.status == "awaiting_human":
        return EXIT_OK
    code = (run.error or {}).get("code") or ""
    mapping = {
        "extract_failed": EXIT_EXTRACT,
        "no_input": EXIT_DATA,
        "normalize_failed": EXIT_TOOL,
        "unit_unavailable": EXIT_TOOL,
        "check_failed": EXIT_TOOL,
        "unreadable_documents": EXIT_DATA,
        "network_denied": EXIT_SOURCE,
        "budget_exhausted": EXIT_SOURCE,
    }
    return mapping.get(code, 3)


@app.command("coverage")
def coverage_command(
    profile: list[str] = typer.Option(None, "--profile", help="対象プロファイル（複数可）"),
    property_: list[str] = typer.Option(None, "--property", help="対象物性（複数可）"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """要求プロファイルに対する充足（Coverage）を読み取りだけで算定する。"""
    try:
        settings = _settings(store)
        workspace = Workspace(settings=settings, documents_paths=[])
        payloads = settings.store.list_profiles()
        if profile:
            wanted = {item.strip() for item in profile if item.strip()}
            payloads = [item for item in payloads if str(item.get("profile_id")) in wanted]
            missing = wanted - {str(item.get("profile_id")) for item in payloads}
            if missing:
                raise UsageError(
                    f"profile not found: {', '.join(sorted(missing))}",
                    hint="`matkit batch plan` で利用できるプロファイルを確認できる",
                )
        if not payloads:
            raise UsageError(
                "no study profile found",
                hint="調査プロファイル（studies/<id>/profile.json）を作るか --profile を指定する",
            )
        reports = [
            build_coverage(workspace, payload, properties=list(property_ or []) or None)
            for payload in payloads
        ]
    except MatkitError as exc:
        _die("coverage", exc, json_out)

    if json_out:
        _print_json(
            _envelope(
                "coverage",
                {
                    "reports": [report.model_dump(mode="json") for report in reports],
                    "limitations": reports[0].limitations if reports else [],
                },
            )
        )
    else:
        for index, report in enumerate(reports):
            if index:
                typer.echo("")
            typer.echo(render_coverage(report))
    # 不足は調査結果であり、CLI の失敗ではない（docs/09）。
    raise typer.Exit(EXIT_OK)


@app.command("acquisitions")
def acquisitions_command(
    raw_id: str | None = typer.Argument(None, help="原本 ID（省略時は全件）"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """取得イベントを表示する（同じ原本をいつ・どこから得たか）。"""
    try:
        settings = _settings(store)
        items = list_acquisitions(settings, raw_id=raw_id)
    except MatkitError as exc:
        _die("acquisitions", exc, json_out)
    if json_out:
        _print_json(
            _envelope(
                "acquisitions",
                {"acquisitions": [item.model_dump(mode="json") for item in items]},
            )
        )
        raise typer.Exit(EXIT_OK)
    if not items:
        typer.echo("取得の記録は無い（fetch か extract で原本を保存すると記録される）")
        raise typer.Exit(EXIT_OK)
    for item in items:
        typer.echo(
            f"{item.retrieved_at.isoformat()}  {item.raw_id}  {item.source_id:<10} "
            f"{item.access_method:<10} {item.url or item.record or '-'}"
        )
        if item.robots_allowed is None:
            robots = "unknown"
        else:
            robots = "allowed" if item.robots_allowed else "disallowed"
        typer.echo(
            f"  license={item.license.id} robots={robots} acquisitions={item.acquisition_id}"
        )
    typer.echo("note: 内容の識別（raw_id）と取得の識別（acquisition_id）は別")
    raise typer.Exit(EXIT_OK)


@app.command("db")
def db_command(
    material: str | None = typer.Option(None, "--material", help="材料キーまたは名称（完全一致）"),
    grade: str | None = typer.Option(None, "--grade", help="規格・グレード（完全一致）"),
    property_: str | None = typer.Option(None, "--property", help="物性キー"),
    temperature: str | None = typer.Option(None, "--temperature", help="温度（この温度を含む値）"),
    temperature_unit: str = typer.Option("K", "--temperature-unit", help="温度の単位"),
    state: str = typer.Option("all", "--state", help="all / verified / adopted"),
    profile: str | None = typer.Option(None, "--profile", help="採用の用途（adopted では必須）"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """保存済みの観測を検索する（読み取りのみ。条件・値種別・根拠を隠さない）。"""
    try:
        settings = _settings(store)
        result = query_observations(
            settings,
            material=material,
            grade=grade,
            property_key=property_,
            temperature=temperature,
            temperature_unit=temperature_unit,
            state=state,  # type: ignore[arg-type]
            profile_id=profile,
        )
    except MatkitError as exc:
        _die("db", exc, json_out)
    if json_out:
        _print_json(_envelope("db", result.model_dump(mode="json")))
        raise typer.Exit(EXIT_OK)
    typer.echo(
        f"{result.counts['matched']} / {result.counts['scanned']} 件"
        f"（state={result.query['state']}"
        + (f", profile={result.query['profile']}" if result.query["profile"] else "")
        + "）"
    )
    for row in result.rows:
        marks = []
        if row.source_verified:
            marks.append("照合")
        if row.adoption:
            marks.append(row.adoption)
        if not row.checked:
            marks.append("未検査")
        elif row.errors:
            marks.append(f"error{row.errors}")
        if row.review_stale:
            marks.append("失効")
        value = (
            " ".join(row.values_normalized) + f" {row.unit}"
            if row.values_normalized
            else row.value_raw
        )
        typer.echo(
            f"  {row.property or '(unmapped)':<24} {value:<28} "
            f"[{row.value_basis}] "
            f"{row.temperature_k + ' K' if row.temperature_k else '温度未記載':<12} "
            f"{', '.join(marks) or '-'}"
        )
        typer.echo(f"    {row.source_id} {row.url or ''} raw={row.raw_id} rec={row.record_id}")
    if result.counts.get("excluded_temperature"):
        typer.echo(
            f"note: 温度が無い/一致しない値 {result.counts['excluded_temperature']} 件を除外"
        )
    typer.echo(f"note: {result.notes[0]}")
    raise typer.Exit(EXIT_OK)


@app.command("export")
def export_command(
    profile: str = typer.Option(..., "--profile", help="対象プロファイル"),
    property_: list[str] = typer.Option(None, "--property", help="対象物性（複数可）"),
    format_: str = typer.Option("markdown", "--format", help="markdown / json"),
    out: str | None = typer.Option(None, "--out", help="出力先（省略時は標準出力）"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """要求・Coverage・採用値・根拠・不足理由を調査結果として出力する。"""
    if format_ not in {"markdown", "json"}:
        _die("export", UsageError(f"unknown format: {format_}"), json_out)
    try:
        settings = _settings(store)
        payload = settings.store.get_profile(profile)
        if payload is None:
            raise DataError(f"profile not found: {profile}")
        report = build_export(settings, payload, properties=list(property_ or []) or None)
    except MatkitError as exc:
        _die("export", exc, json_out)

    if format_ == "json":
        artifact = json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    else:
        artifact = export_markdown(report) + "\n"
    target = Path(out) if out else None
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(artifact, encoding="utf-8")
    if json_out:
        _print_json(
            _envelope(
                "export",
                {
                    "format": format_,
                    "path": str(target) if target else None,
                    "coverage": [
                        {"property": item["property"], "state": item["state"]}
                        for item in report.coverage
                    ],
                    "observations": len(report.observations),
                    "excluded": len(report.excluded),
                    "shortfalls": len(report.shortfalls),
                },
            )
        )
        raise typer.Exit(EXIT_OK)
    if target is None:
        typer.echo(artifact, nl=False)
    else:
        typer.echo(f"wrote {target} ({len(report.observations)} 値, {len(report.excluded)} 除外)")
    raise typer.Exit(EXIT_OK)


review_app = typer.Typer(
    add_completion=False, help="原本照合と用途別採用の記録（元の文書は変更しない）"
)
app.add_typer(review_app, name="review")


@review_app.command("verify")
def review_verify(
    record_id: str = typer.Argument(..., help="観測（レコード）ID"),
    document: str | None = typer.Option(
        None, "--document", help="文書 ID（同名レコードがある場合）"
    ),
    outcome: str = typer.Option(
        "matches", "--outcome", help="matches / partially_matches / does_not_match"
    ),
    method: str = typer.Option("human", "--method", help="human / deterministic_quote_match"),
    actor: str = typer.Option(..., "--actor", help="確認した人（必須）"),
    note: str | None = typer.Option(None, "--note"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """値を原本と照合した結果を記録する（値そのものは変更しない）。"""
    if outcome not in {"matches", "partially_matches", "does_not_match"}:
        _die("review verify", UsageError(f"unknown outcome: {outcome}"), json_out)
    if method not in {"human", "deterministic_quote_match"}:
        _die("review verify", UsageError(f"unknown method: {method}"), json_out)
    try:
        settings = _settings(store)
        verification = record_verification(
            settings,
            record_id=record_id,
            document_id=document,
            actor=actor,
            outcome=outcome,  # type: ignore[arg-type]
            method=method,  # type: ignore[arg-type]
            notes=note,
        )
    except MatkitError as exc:
        _die("review verify", exc, json_out)
    if json_out:
        _print_json(
            _envelope("review verify", {"verification": verification.model_dump(mode="json")})
        )
    else:
        typer.echo(f"{verification.verification_id}  {verification.record_id}")
        typer.echo(
            f"  outcome={verification.outcome} method={verification.method} "
            f"actor={verification.actor}"
        )
        typer.echo(f"  fingerprint={verification.record_fingerprint[:16]}...")
        typer.echo("  note: 照合の記録であり、採用や値の変更ではない")
    raise typer.Exit(EXIT_OK)


@review_app.command("decide")
def review_decide(
    record_id: str = typer.Argument(..., help="観測（レコード）ID"),
    profile: str = typer.Option(..., "--profile", help="用途を決める要求プロファイル"),
    decision: str = typer.Option("adopt", "--decision", help="adopt / reject / hold"),
    reason: str = typer.Option(..., "--reason", help="判断の理由（必須）"),
    purpose: str | None = typer.Option(None, "--purpose", help="用途（adopt では必須）"),
    rights_basis: str | None = typer.Option(
        None, "--rights-basis", help="利用・再配布の根拠（adopt では必須）"
    ),
    actor: str = typer.Option(..., "--actor", help="判断した人（必須）"),
    note: str | None = typer.Option(None, "--note"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """用途別の採否を記録する。`adopt` は原本照合済みの値にだけ許す。"""
    if decision not in {"adopt", "reject", "hold"}:
        _die("review decide", UsageError(f"unknown decision: {decision}"), json_out)
    try:
        settings = _settings(store)
        adoption = record_decision(
            settings,
            record_id=record_id,
            profile_id=profile,
            decision=decision,  # type: ignore[arg-type]
            reason=reason,
            actor=actor,
            purpose=purpose,
            rights_basis=rights_basis,
            notes=note,
        )
    except MatkitError as exc:
        _die("review decide", exc, json_out)
    if json_out:
        _print_json(_envelope("review decide", {"decision": adoption.model_dump(mode="json")}))
    else:
        typer.echo(f"{adoption.decision_id}  {adoption.record_id}  {adoption.decision}")
        typer.echo(
            f"  profile={adoption.profile_id} rev.{adoption.profile_revision} "
            f"purpose={adoption.purpose or '-'}"
        )
        typer.echo(f"  reason={adoption.reason}")
        if adoption.rights_basis:
            typer.echo(f"  rights={adoption.rights_basis}")
        typer.echo(f"  fingerprint={adoption.record_fingerprint[:16]}...")
    raise typer.Exit(EXIT_OK)


@review_app.command("list")
def review_list(
    record: str | None = typer.Option(None, "--record", help="観測 ID で絞る"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """保存済みの照合・採否の記録を表示する（追記のみ・失効は Coverage が判定）。"""
    try:
        settings = _settings(store)
        verifications = [
            item for item in list_verifications(settings) if not record or item.record_id == record
        ]
        decisions = [
            item for item in list_decisions(settings) if not record or item.record_id == record
        ]
    except MatkitError as exc:
        _die("review list", exc, json_out)
    if json_out:
        _print_json(
            _envelope(
                "review list",
                {
                    "verifications": [item.model_dump(mode="json") for item in verifications],
                    "decisions": [item.model_dump(mode="json") for item in decisions],
                },
            )
        )
        raise typer.Exit(EXIT_OK)
    typer.echo(f"Verifications ({len(verifications)})")
    for item in verifications:
        typer.echo(
            f"  {item.record_id:<28} {item.outcome:<16} {item.method:<24} "
            f"{item.actor:<12} {item.verified_at.isoformat()}"
        )
    typer.echo(f"Decisions ({len(decisions)})")
    for item in decisions:
        typer.echo(
            f"  {item.record_id:<28} {item.decision:<7} {item.profile_id} rev."
            f"{item.profile_revision}  {item.actor:<12} {item.decided_at.isoformat()}"
        )
        typer.echo(f"    reason: {item.reason}")
    typer.echo("note: 内容指紋かプロファイル版が変わった記録は Coverage で失効として扱う")
    raise typer.Exit(EXIT_OK)


batch_app = typer.Typer(add_completion=False, help="差分駆動バッチ（docs/14）")
app.add_typer(batch_app, name="batch")


@batch_app.command("plan")
def batch_plan(
    profile: list[str] = typer.Option(None, "--profile", help="対象プロファイル（複数可）"),
    property_: list[str] = typer.Option(None, "--property", help="対象物性（複数可）"),
    network: str = typer.Option("deny", "--network", help="deny / adopted-only"),
    budget_fetches: int = typer.Option(0, "--budget-fetches", help="取得の上限（バッチ全体）"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """差分だけを出す（取得も書き込みもしない）。"""
    try:
        settings = _settings(store)
        plan = build_plan(
            settings,
            profile_ids=list(profile or []) or None,
            properties=list(property_ or []) or None,
            network=network,
            budget_fetches=budget_fetches,
        )
    except MatkitError as exc:
        _die("batch plan", exc, json_out)
    except ValueError as exc:
        _die("batch plan", DataError(str(exc)), json_out)

    if json_out:
        _print_json(
            _envelope(
                "batch plan",
                {"plan": plan.model_dump(mode="json"), "summary": plan.summary()},
            )
        )
    else:
        typer.echo(digest_markdown(plan))
    raise typer.Exit(EXIT_OK)


@batch_app.command("run")
def batch_run(
    profile: list[str] = typer.Option(None, "--profile", help="対象プロファイル（複数可）"),
    property_: list[str] = typer.Option(None, "--property", help="対象物性（複数可）"),
    network: str = typer.Option("deny", "--network", help="deny / adopted-only"),
    budget_fetches: int = typer.Option(0, "--budget-fetches", help="取得の上限（バッチ全体）"),
    report_approval: str = typer.Option(
        "auto", "--report-approval", help="auto / human（朝の確認待ち）"
    ),
    stop_on_error: bool = typer.Option(False, "--stop-on-error", help="失敗したら中断する"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """差分を実行する（ローカル優先。取得は方針と予算の範囲だけ）。"""
    try:
        settings = _settings(store)
        plan = build_plan(
            settings,
            profile_ids=list(profile or []) or None,
            properties=list(property_ or []) or None,
            network=network,
            budget_fetches=budget_fetches,
        )
        result = execute_plan(
            settings,
            plan,
            report_approval=report_approval,
            stop_on_error=stop_on_error,
        )
        path = save_batch(settings, plan, result)
    except MatkitError as exc:
        _die("batch run", exc, json_out)
    except ValueError as exc:
        _die("batch run", DataError(str(exc)), json_out)

    if json_out:
        _print_json(_envelope("batch run", {"batch": result.summary(), "path": str(path)}))
    else:
        typer.echo(digest_markdown(plan, result))
        typer.echo(f"batch      : {path}")
    raise typer.Exit(EXIT_OK if result.status == "succeeded" else EXIT_INVALID)


@batch_app.command("list")
def batch_list(json_out: bool = JSON_OPTION, store: str | None = STORE_OPTION) -> None:
    """保存済みのバッチを新しい順に表示する。"""
    try:
        settings = _settings(store)
        batches = list_batches(settings)
    except MatkitError as exc:
        _die("batch list", exc, json_out)
    if json_out:
        _print_json(
            _envelope(
                "batch list",
                {
                    "batches": [
                        {
                            "batch_id": item.get("batch_id"),
                            "status": (item.get("summary") or {}).get("status"),
                            "targets": (item.get("summary") or {}).get("targets"),
                        }
                        for item in batches
                    ]
                },
            )
        )
    else:
        for item in batches:
            summary = item.get("summary") or {}
            typer.echo(
                f"{item.get('batch_id')}  {summary.get('status') or '—':<10}"
                f"  targets: {summary.get('targets') or 0}"
            )
        if not batches:
            typer.echo("バッチはまだ無い（matkit batch run）")
    raise typer.Exit(EXIT_OK)


@batch_app.command("status")
def batch_status(
    batch_id: str = typer.Argument(..., help="バッチ ID"),
    json_out: bool = JSON_OPTION,
    store: str | None = STORE_OPTION,
) -> None:
    """バッチの内容と結果を表示する。"""
    try:
        settings = _settings(store)
        payload = load_batch(settings, batch_id)
    except (MatkitError, FileNotFoundError):
        _die("batch status", DataError(f"batch not found: {batch_id}"), json_out)
        return
    if json_out:
        _print_json(_envelope("batch status", payload))
    else:
        typer.echo(digest_markdown_of(payload))
    raise typer.Exit(EXIT_OK)


@batch_app.command("digest")
def batch_digest(
    batch_id: str = typer.Argument(..., help="バッチ ID"),
    store: str | None = STORE_OPTION,
) -> None:
    """ダイジェスト（Markdown）を標準出力へ。"""
    try:
        settings = _settings(store)
        path = settings.store.batch_dir(batch_id) / "digest.md"
        if not path.exists():
            raise FileNotFoundError(batch_id)
        typer.echo(path.read_text(encoding="utf-8"))
    except (MatkitError, FileNotFoundError):
        typer.echo(f"matkit: batch not found: {batch_id}", err=True)
        raise typer.Exit(EXIT_DATA) from None
    raise typer.Exit(EXIT_OK)


def digest_markdown_of(payload: dict[str, Any]) -> str:
    from matkit.agent.batch import BatchPlan, BatchResult

    plan = BatchPlan.model_validate(payload["plan"])
    result = BatchResult.model_validate(payload["result"]) if payload.get("result") else None
    return digest_markdown(plan, result)


@app.command("schema")
def schema_command(
    kind: str = typer.Option("material", "--kind", help="material | raw"),
) -> None:
    """JSON Schema を出力する（`schemas/` と同内容）。"""
    if kind == "material":
        typer.echo(json.dumps(MaterialDocument.model_json_schema(), ensure_ascii=False, indent=2))
    elif kind == "raw":
        typer.echo(json.dumps(RawRecord.model_json_schema(), ensure_ascii=False, indent=2))
    else:
        typer.echo(f"matkit: unknown kind: {kind}", err=True)
        raise typer.Exit(EXIT_USAGE)
    raise typer.Exit(EXIT_OK)


def main() -> None:
    """エントリポイント。想定外の例外は終了コード 70 にまとめる。"""
    import os

    try:
        app()
    except SystemExit:
        raise
    except KeyboardInterrupt:
        typer.echo("matkit: interrupted", err=True)
        raise SystemExit(130) from None
    except Exception as exc:  # noqa: BLE001 - 最後の砦
        if os.environ.get("MATKIT_DEBUG"):
            raise
        typer.echo(f"matkit: unexpected error: {type(exc).__name__}: {exc}", err=True)
        typer.echo("hint: MATKIT_DEBUG=1 で詳細（traceback）を表示する", err=True)
        raise SystemExit(70) from None


if __name__ == "__main__":  # pragma: no cover
    main()
