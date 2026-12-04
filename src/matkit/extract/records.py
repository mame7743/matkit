"""抽出結果から `PropertyRecord` を組み立てる共通処理。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from matkit.config import load_property_aliases
from matkit.models import (
    Condition,
    License,
    Locator,
    MaterialInfo,
    PropertyRecord,
    Provenance,
    Quantity,
    RawRecord,
)
from matkit.store import slugify


@dataclass
class Context:
    """1 つの原本を抽出するときの文脈。"""

    raw: RawRecord
    material: MaterialInfo
    extractor: str
    license: License
    aliases: dict[str, str] = field(default_factory=dict)
    unmapped: dict[str, str] = field(default_factory=dict)
    counter: int = 0

    @classmethod
    def build(cls, raw: RawRecord, material: MaterialInfo, extractor: str) -> Context:
        data = load_property_aliases()
        return cls(
            raw=raw,
            material=material,
            extractor=extractor,
            license=raw.license,
            aliases={str(k): str(v) for k, v in data.get("aliases", {}).items()},
            unmapped={str(k): str(v) for k, v in data.get("explicitly_unmapped", {}).items()},
        )

    def next_index(self) -> int:
        self.counter += 1
        return self.counter


def normalize_label(label: str) -> str:
    """見出しを対応表検索用に正規化する（括弧・脚注・記号を落とす）。"""
    text = re.sub(r"\[[^\]]*\]", " ", label)
    text = re.sub(r"\([^)]*\)", " ", text)
    text = text.replace("’", "'").replace("′", "'")
    text = text.replace("_", " ")
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def map_property(label: str, context: Context) -> tuple[str | None, str | None]:
    """見出しから `unit` の物性キーを引く。(キー, 対応しない理由)。"""
    key = normalize_label(label)
    if key in context.aliases:
        return context.aliases[key], None
    if key in context.unmapped:
        return None, context.unmapped[key]
    return None, "no canonical property key is registered for this label"


def citation_for(context: Context) -> str:
    parts = [context.raw.source_label]
    if context.raw.record:
        parts.append(context.raw.record)
    if context.raw.url:
        parts.append(context.raw.url)
    return " - ".join(parts[:2]) + (f", {context.raw.url}" if context.raw.url else "")


def make_record(
    context: Context,
    *,
    name_raw: str,
    quantity: Quantity,
    raw_text: str,
    locator: Locator,
    conditions: list[Condition] | None = None,
    applicability: dict[str, str] | None = None,
    notes: list[str] | None = None,
) -> PropertyRecord:
    index = context.next_index()
    key, reason = map_property(name_raw, context)
    record_notes = list(notes or [])
    if key is None and reason:
        record_notes.append(f"unmapped property: {reason}")
    material_key = context.material.key or slugify(context.material.name)
    ident = f"{material_key}:{key or slugify(normalize_label(name_raw)) or 'unknown'}:"
    ident += f"{context.raw.raw_id.replace('raw-', '')}:{index:02d}"
    provenance = Provenance(
        raw_id=context.raw.raw_id,
        raw_sha256=context.raw.sha256,
        source_id=context.raw.source_id,
        url=context.raw.url,
        record=context.raw.record,
        retrieved_at=context.raw.retrieved_at,
        license=context.license,
        extractor=context.extractor,
        locator=locator,
        citation=citation_for(context),
    )
    return PropertyRecord(
        id=ident,
        property=key,
        name_raw=name_raw,
        value=quantity,
        raw_text=raw_text,
        conditions=conditions or [],
        applicability=applicability or {},
        status="extracted",
        provenance=provenance,
        notes=record_notes,
    )


def merge_conditions(*groups: list[Condition]) -> list[Condition]:
    merged: list[Condition] = []
    seen: set[tuple[str, str, str]] = set()
    for group in groups:
        for condition in group:
            fingerprint = (
                condition.name,
                condition.text or "",
                " ".join(condition.quantity.values) if condition.quantity else "",
            )
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            merged.append(condition)
    return merged


def locator(kind: str, detail: dict[str, Any], excerpt: str) -> Locator:
    if kind not in {
        "html-infobox-row",
        "html-table-cell",
        "csv-row",
        "json-pointer",
        "pdf-page",
        "filename",
        "manual",
    }:
        kind = "manual"
    return Locator(kind=kind, detail=detail, excerpt=excerpt[:400])
