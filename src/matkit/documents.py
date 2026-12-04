"""材料文書の組み立て・統合・保存。"""

from __future__ import annotations

from pathlib import Path

from matkit import __version__
from matkit.config import catalog_materials, resolve_material
from matkit.errors import DataError
from matkit.extract import ExtractionOutcome
from matkit.models import (
    Generator,
    MaterialDocument,
    MaterialInfo,
    PropertyRecord,
    RawRecord,
    RawReference,
    utc_now,
)
from matkit.store import dump_json, load_json


def material_from_raw(raw: RawRecord) -> MaterialInfo:
    """原本のメタデータから材料情報を作る。カタログに無ければ分かる範囲だけ。"""
    candidates = [raw.material_key, raw.material_hint, raw.record]
    for candidate in candidates:
        if not candidate:
            continue
        entry = resolve_material(str(candidate))
        if entry is not None:
            return MaterialInfo(
                name=str(entry.get("name")),
                key=str(entry.get("key")),
                aliases=[str(alias) for alias in entry.get("aliases", [])],
                symbol=entry.get("symbol"),
                notes=[str(note) for note in entry.get("notes", [])],
            )
    name = raw.material_hint or raw.record
    if not name:
        raise DataError(
            "cannot determine the material name of this raw",
            hint="`matkit fetch --material <name>` で取得するか、抽出時に --material を指定する",
        )
    notes = [
        "this material is not in the catalog; name, grade and standard stay as written "
        "in the source",
    ]
    known = ", ".join(str(m.get("name")) for m in catalog_materials()) or "none"
    notes.append(f"catalogued materials: {known}")
    return MaterialInfo(name=str(name), notes=notes)


def merge_material(base: MaterialInfo, extracted: MaterialInfo | None) -> MaterialInfo:
    """原本が名乗る材料情報を、カタログ由来の材料情報へ足す（名前はカタログ優先）。"""
    if extracted is None:
        return base
    if extracted.name and extracted.name != base.name and extracted.name not in base.aliases:
        base.aliases.append(extracted.name)
    for field_name in ("uns", "grade", "standard", "form", "state"):
        if getattr(base, field_name) is None and getattr(extracted, field_name):
            setattr(base, field_name, getattr(extracted, field_name))
    for note in extracted.notes:
        if note not in base.notes:
            base.notes.append(note)
    return base


def raw_reference(raw: RawRecord) -> RawReference:
    return RawReference(
        raw_id=raw.raw_id,
        sha256=raw.sha256,
        source_id=raw.source_id,
        url=raw.url,
        record=raw.record,
        retrieved_at=raw.retrieved_at,
        license=raw.license,
    )


def document_from_extraction(
    raw: RawRecord,
    outcome: ExtractionOutcome,
    material: MaterialInfo,
) -> MaterialDocument:
    now = utc_now()
    return MaterialDocument(
        material=merge_material(material, outcome.material),
        properties=outcome.properties,
        correlations=outcome.correlations,
        raws=[raw_reference(raw)],
        created_at=now,
        updated_at=now,
        generator=Generator(version=__version__),
        notes=list(outcome.notes),
    )


def merge_documents(base: MaterialDocument, incoming: MaterialDocument) -> MaterialDocument:
    """同じ抽出物性 id は置き換え、新しいものは追記する（順序は決定的）。"""
    order = [p.id for p in base.properties]
    merged: dict[str, PropertyRecord] = {p.id: p for p in base.properties}
    for record in incoming.properties:
        merged[record.id] = record
        if record.id not in order:
            order.append(record.id)
    correlations = {c.id: c for c in base.correlations}
    for correlation in incoming.correlations:
        correlations[correlation.id] = correlation
    raws = {r.raw_id: r for r in base.raws}
    for reference in incoming.raws:
        raws[reference.raw_id] = reference
    notes = list(base.notes)
    for note in incoming.notes:
        if note not in notes:
            notes.append(note)
    base.properties = [merged[ident] for ident in order]
    base.correlations = list(correlations.values())
    base.raws = list(raws.values())
    base.notes = notes
    base.updated_at = utc_now()
    return base


def load_document(path: Path | str) -> MaterialDocument:
    return MaterialDocument.model_validate(load_json(Path(path)))


def document_json(document: MaterialDocument) -> str:
    return dump_json(document.model_dump(mode="json"))


def save_document(document: MaterialDocument, path: Path | str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document_json(document), encoding="utf-8")
    return target


def canonical_citation(document: MaterialDocument) -> str:
    """文書全体の推奨引用文（ライセンスの attribution を保つ）。"""
    parts: list[str] = []
    for reference in document.raws:
        attribution = reference.license.attribution or reference.license.id
        where = reference.url or reference.record or reference.raw_id
        parts.append(f"{attribution} - {where}")
    return "; ".join(parts)
