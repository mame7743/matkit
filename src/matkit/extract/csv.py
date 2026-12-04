"""CSV からの抽出（表形式の定型データ）。"""

from __future__ import annotations

import csv
import io

from matkit.errors import ExtractionError
from matkit.extract.html import _COLUMN_ALIASES, _column_map  # noqa: PLC2701 - 列名の対応を共有
from matkit.extract.quantity import extract_parentheticals, normalize_notation, split_quantity
from matkit.extract.records import Context, locator, make_record, merge_conditions
from matkit.models import Condition, PropertyRecord


def decode_csv(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp932"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractionError("CSV could not be decoded as utf-8 or cp932")


def guess_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:20])
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        return ","


def _cell(row: list[str], columns: dict[str, int], name: str) -> str:
    index = columns.get(name)
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def extract_csv(data: bytes, context: Context) -> list[PropertyRecord]:
    text = decode_csv(data)
    reader = csv.reader(io.StringIO(text), delimiter=guess_delimiter(text))
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if len(rows) < 2:
        raise ExtractionError(
            "CSV has no data rows",
            hint="1 行目をヘッダー（property, value, unit など）にする",
        )
    header = [cell.strip() for cell in rows[0]]
    columns = _column_map(header)
    missing = [name for name in ("property", "value") if name not in columns]
    if missing:
        raise ExtractionError(
            f"CSV header is missing required column(s): {', '.join(missing)}",
            hint=f"ヘッダー: {', '.join(header)} / 必要な列: property, value（unit は任意）",
        )
    records: list[PropertyRecord] = []
    for row_index, row in enumerate(rows[1:], start=2):
        property_name = _cell(row, columns, "property")
        value_text = _cell(row, columns, "value")
        if not property_name or not value_text:
            continue
        unit_text = _cell(row, columns, "unit")
        combined = f"{value_text} {unit_text}".strip() if unit_text else value_text
        condition_text = _cell(row, columns, "condition")
        notes = [f"source row {row_index}"]
        notes_text = _cell(row, columns, "notes")
        if notes_text:
            notes.append(notes_text)
        quantity = split_quantity(combined)
        value_main, value_conditions, value_notes = extract_parentheticals(combined)
        if value_notes:
            notes.extend(value_notes)
            quantity = split_quantity(value_main)
        conditions: list[Condition] = list(value_conditions)
        if condition_text:
            _, parsed, _ = extract_parentheticals(f"({condition_text})")
            if parsed:
                conditions = merge_conditions(conditions, parsed)
            else:
                conditions = merge_conditions(
                    conditions, [Condition(name="reference", text=condition_text)]
                )
        applicability: dict[str, str] = {}
        grade = _cell(row, columns, "grade")
        if grade:
            applicability["grade"] = grade
        records.append(
            make_record(
                context,
                name_raw=property_name,
                quantity=quantity,
                raw_text=normalize_notation(combined),
                locator=locator(
                    "csv-row",
                    {
                        "row": row_index,
                        "header": header,
                        "columns": columns,
                    },
                    excerpt=",".join(row)[:400],
                ),
                conditions=conditions,
                applicability=applicability,
                notes=notes,
            )
        )
    if not records:
        raise ExtractionError("no property rows were found in the CSV")
    return records


__all__ = ["_COLUMN_ALIASES", "extract_csv", "guess_delimiter"]
