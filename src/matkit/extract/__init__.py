"""抽出のディスパッチ。

定型データ（HTML テーブル・infobox・CSV）は通常のプログラムで抽出する。
非定型文書（PDF 本文・自由記述）は MVP では抽出せず、明確に失敗させる。
LLM 抽出アダプターは `Extractor` と同じ形で追加できる（docs/02-architecture.md）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from matkit.errors import ExtractionError
from matkit.extract.csv import extract_csv
from matkit.extract.html import extract_infobox, extract_tables, parse_html
from matkit.extract.records import Context
from matkit.models import MaterialInfo, PropertyRecord, RawRecord
from matkit.store import ext_for_path


@dataclass
class ExtractionOutcome:
    extractor: str
    properties: list[PropertyRecord]
    notes: list[str] = field(default_factory=list)


class Extractor(Protocol):
    """抽出アダプターの形（LLM 抽出もこの形で追加する）。"""

    id: str

    def supports(self, raw: RawRecord) -> bool: ...

    def extract(self, raw: RawRecord, data: bytes, material: MaterialInfo) -> ExtractionOutcome: ...


@dataclass
class HtmlExtractor:
    id: str = "html-infobox+table/0.1.0"

    def supports(self, raw: RawRecord) -> bool:
        return _suffix(raw) in {".html", ".htm"} or "html" in (raw.content_type or "")

    def extract(self, raw: RawRecord, data: bytes, material: MaterialInfo) -> ExtractionOutcome:
        context = Context.build(raw, material, self.id)
        root = parse_html(data)
        properties = extract_infobox(root, context)
        notes: list[str] = []
        if properties:
            notes.append(f"extracted {len(properties)} rows from the infobox")
        table_properties = extract_tables(root, context)
        if table_properties:
            notes.append(f"extracted {len(table_properties)} rows from tables")
            properties.extend(table_properties)
        if not properties:
            raise ExtractionError(
                "no property table or infobox was found in this HTML",
                hint=(
                    "定型テーブル（property/value/unit 列）か infobox を持つページだけを"
                    "対象にしている。非定型文書からの抽出は LLM アダプター（将来）で扱う。"
                ),
            )
        return ExtractionOutcome(extractor=self.id, properties=properties, notes=notes)


@dataclass
class CsvExtractor:
    id: str = "csv-table/0.1.0"

    def supports(self, raw: RawRecord) -> bool:
        return _suffix(raw) == ".csv" or "csv" in (raw.content_type or "")

    def extract(self, raw: RawRecord, data: bytes, material: MaterialInfo) -> ExtractionOutcome:
        context = Context.build(raw, material, self.id)
        properties = extract_csv(data, context)
        return ExtractionOutcome(
            extractor=self.id,
            properties=properties,
            notes=[f"extracted {len(properties)} rows from the CSV table"],
        )


EXTRACTORS: list[Extractor] = [HtmlExtractor(), CsvExtractor()]


def _suffix(raw: RawRecord) -> str:
    from pathlib import Path

    return ext_for_path(Path(raw.path))


def extractor_for(raw: RawRecord) -> Extractor:
    for extractor in EXTRACTORS:
        if extractor.supports(raw):
            return extractor
    hint_map = {
        ".pdf": "PDF 抽出（pdfplumber）は MVP の対象外。docs/07-plan.md の Phase 3 で扱う。",
        ".json": "JSON 抽出アダプターは未実装。CSV か HTML に変換して渡す。",
    }
    raise ExtractionError(
        f"no extractor supports this raw ({raw.path}, content_type={raw.content_type})",
        hint=hint_map.get(_suffix(raw), "対応形式は HTML / CSV。`matkit sources` を確認する。"),
    )


def extract(raw: RawRecord, data: bytes, material: MaterialInfo) -> ExtractionOutcome:
    return extractor_for(raw).extract(raw, data, material)


__all__ = [
    "EXTRACTORS",
    "CsvExtractor",
    "ExtractionOutcome",
    "Extractor",
    "HtmlExtractor",
    "extract",
    "extractor_for",
]
