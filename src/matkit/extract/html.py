"""HTML からの抽出。

対象は (1) Wikipedia などの infobox（``th.infobox-label`` / ``td.infobox-data``）と
(2) 見出し行を持つ縦長テーブル（property / value / unit 列）。どちらも定型データ
なので通常のプログラムで抽出する。非定型文書は MVP の対象外（LLM 抽出は将来）。
"""

from __future__ import annotations

import re

from lxml import html as lxml_html

from matkit.extract.quantity import (
    extract_parentheticals,
    looks_like_unit,
    normalize_notation,
    split_quantity,
)
from matkit.extract.records import (
    Context,
    locator,
    make_record,
    merge_conditions,
)
from matkit.models import Condition, PropertyRecord

INFEASIBLE_TAGS = ("style", "script")


def parse_html(data: bytes) -> lxml_html.HtmlElement:
    parser = lxml_html.HTMLParser(recover=True, encoding="utf-8")
    return lxml_html.document_fromstring(data, parser=parser)


def flatten_text(element: lxml_html.HtmlElement) -> str:
    """セルの可視テキストを 1 行にする。

    脚注（``sup.reference``）は落とし、``<sup>`` の指数は ``^`` 表記に直す。
    これを忘れると ``g/cm<sup>3</sup>`` が ``g/cm3`` になり、単位として壊れる。
    """
    for tag in INFEASIBLE_TAGS:
        for bad in element.xpath(f".//{tag}"):
            bad.drop_tree()
    for ref in element.xpath(".//sup[contains(@class, 'reference')]"):
        ref.drop_tree()
    for ref in element.xpath(".//sup[contains(@class, 'noprint')]"):
        ref.drop_tree()
    for sup in element.xpath(".//sup"):
        inner = "".join(sup.itertext()).strip()
        sup.text = f"^{inner}"
        for child in list(sup):
            sup.remove(child)
    text = element.text_content()
    text = text.replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _is_infobox(element: lxml_html.HtmlElement) -> bool:
    classes = (element.get("class") or "").split()
    return "infobox" in classes


def _direct_rows(table: lxml_html.HtmlElement) -> list[lxml_html.HtmlElement]:
    rows = []
    for row in table.iter("tr"):
        ancestors = row.xpath("ancestor::table[1]")
        if ancestors and ancestors[0] is table:
            rows.append(row)
    return rows


def extract_infobox(root: lxml_html.HtmlElement, context: Context) -> list[PropertyRecord]:
    """記事冒頭の infobox から物性値を取り出す。"""
    tables = [table for table in root.iter("table") if _is_infobox(table)]
    if not tables:
        return []
    table = tables[0]
    records: list[PropertyRecord] = []
    skipped: list[str] = []
    for row_index, row in enumerate(_direct_rows(table)):
        label_cell = row.xpath("./th[contains(@class, 'infobox-label')]")
        if not label_cell:
            label_cell = row.xpath("./th[@scope='row']")
        data_cells = row.xpath("./td[contains(@class, 'infobox-data')]")
        if not data_cells:
            data_cells = row.xpath("./td")
        if not label_cell or not data_cells:
            continue
        label = flatten_text(label_cell[0])
        value_text = flatten_text(data_cells[0])
        if not label or not value_text:
            continue
        record = _record_from_pair(
            context,
            label=label,
            value_text=value_text,
            row_index=row_index,
            cell_index=0,
        )
        # infobox は物性値以外の行（原子番号・結晶構造・命名など）も含む。
        # 物性キーが決まる行、または単位を持つ測定値の行だけを採用し、
        # それ以外は抽出せずに記録する（推測で物性名を付けない）。
        if record.property is not None or (
            record.value.values and looks_like_unit(record.value.unit)
        ):
            records.append(record)
        else:
            skipped.append(label)
    if skipped:
        context.raw.notes.append(
            "infobox rows skipped (not material property values): " + ", ".join(skipped)
        )
    return records


def _record_from_pair(
    context: Context,
    *,
    label: str,
    value_text: str,
    row_index: int,
    cell_index: int,
    table_index: int = 0,
    locator_kind: str = "html-infobox-row",
) -> PropertyRecord:
    label_text = normalize_notation(label)
    value_normalized = normalize_notation(value_text)
    label_main, label_conditions, label_notes = extract_parentheticals(label_text)
    value_main, value_conditions, value_notes = extract_parentheticals(value_normalized)
    quantity = split_quantity(value_main)
    notes = [*label_notes, *value_notes]
    if quantity.unit_raw and quantity.unit and quantity.unit != quantity.unit_raw:
        notes.append(
            f"unit text was rewritten for the unit tool: {quantity.unit_raw!r} -> {quantity.unit!r}"
        )
    return make_record(
        context,
        name_raw=label,
        quantity=quantity,
        raw_text=value_normalized,
        locator=locator(
            locator_kind,
            {
                "table": table_index,
                "row": row_index,
                "value_cell": cell_index,
                "label": label,
                "value_text": value_text,
            },
            excerpt=f"{label}: {value_text}",
        ),
        conditions=merge_conditions(label_conditions, value_conditions),
        notes=notes,
    )


# --- 縦長テーブル（property / value / unit 列） ---

_COLUMN_ALIASES = {
    "property": {"property", "name", "quantity", "物性", "物性名"},
    "value": {"value", "values", "数値", "値"},
    "unit": {"unit", "units", "単位"},
    "condition": {"condition", "conditions", "temperature", "at", "条件", "温度"},
    "grade": {"grade", "standard", "uns", "規格", "グレード"},
    "notes": {"note", "notes", "remark", "remarks", "備考"},
}


def _column_map(header: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for index, cell in enumerate(header):
        key = cell.strip().lower()
        for canonical, aliases in _COLUMN_ALIASES.items():
            if key in aliases and canonical not in mapping:
                mapping[canonical] = index
    return mapping


def extract_tables(root: lxml_html.HtmlElement, context: Context) -> list[PropertyRecord]:
    """見出し行に property / value 列を持つテーブルを読む。"""
    records: list[PropertyRecord] = []
    for table_index, table in enumerate(root.iter("table")):
        if _is_infobox(table):
            continue
        rows = _direct_rows(table)
        if len(rows) < 2:
            continue
        header = [flatten_text(cell) for cell in rows[0].xpath("./th|./td")]
        columns = _column_map(header)
        if "property" not in columns or "value" not in columns:
            continue
        for row_index, row in enumerate(rows[1:], start=1):
            cells = [flatten_text(cell) for cell in row.xpath("./th|./td")]
            if len(cells) < 2:
                continue
            property_name = cells[columns["property"]] if columns["property"] < len(cells) else ""
            value_text = cells[columns["value"]] if columns["value"] < len(cells) else ""
            if not property_name or not value_text:
                continue
            unit_text = ""
            if "unit" in columns and columns["unit"] < len(cells):
                unit_text = cells[columns["unit"]]
            condition_text = ""
            if "condition" in columns and columns["condition"] < len(cells):
                condition_text = cells[columns["condition"]]
            combined = f"{value_text} {unit_text}".strip() if unit_text else value_text
            record = _record_from_pair(
                context,
                label=property_name,
                value_text=combined,
                row_index=row_index,
                cell_index=columns["value"],
                table_index=table_index,
                locator_kind="html-table-cell",
            )
            if condition_text:
                condition_main, conditions, _ = extract_parentheticals(f"({condition_text})")
                if conditions:
                    record.conditions = merge_conditions(record.conditions, conditions)
                else:
                    record.conditions = merge_conditions(
                        record.conditions, [Condition(name="reference", text=condition_text)]
                    )
            records.append(record)
    return records
