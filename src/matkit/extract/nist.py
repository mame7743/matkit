"""NIST Cryogenics（TRC）の曲線フィット表から `Correlation` を取り出す。

この抽出器が扱うのは **物性値ではなく相関式**（係数 a〜i、適用温度範囲、適合誤差）である。
式の形はページごとに文章で書かれているため、認識できた形だけ `form` に入れ、
認識できない・一意に決められない場合は `form=None` と理由を残して **評価しない**。

式の帰属ルール（決定的）:

1. 式ブロックの見出しが物性名を含む場合（例 ``For Thermal Conductivity only:``）、
   その物性の列にだけ適用する。
2. 物性名を含まない式ブロックは、文書順で直前にある物性表の列に適用する。
3. 適用候補が 0 件なら「式が無い」、2 件以上なら「曖昧」として `form=None`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from lxml import html as lxml_html

from matkit.extract.html import _direct_rows, flatten_text, parse_html
from matkit.extract.outcome import ExtractionOutcome
from matkit.extract.quantity import looks_like_unit
from matkit.extract.records import (
    Context,
    locator,
    map_property,
    normalize_label,
)
from matkit.models import (
    Coefficient,
    Correlation,
    MaterialInfo,
    Provenance,
    TemperatureRange,
)
from matkit.store import slugify

EXTRACTOR_ID = "nist-cryo-correlation/0.1.0"

_HEADER_RE = re.compile(
    r"Material\s+Properties:\s*(?P<name>.+?)\s*(?:\(\s*UNS\s*(?P<uns>[^)]+)\))?\s*$",
    re.IGNORECASE,
)
_SYMBOL_RE = re.compile(r"^[a-j]\s*>?$")
_SCALE_RE = re.compile(r"^10\s*\^?\s*([-+−]?\d+)\s*(?P<rest>.*)$")
_RANGE_RE = re.compile(
    r"^(?P<low>[-+]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?:K)?\s*[-–~]\s*(?P<high>[-+]?(?:\d+(?:\.\d+)?|\.\d+))"
)
_DASH_PRODUCT_RE = re.compile(r"(?<=[A-Za-z)\]])\s*-\s*(?=[A-Za-z(])")
_VARIANT_RE = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z '()/]*?)\s+(?P<key>[A-Za-z]{2,8})\s*=\s*(?P<value>\S+)\s*$"
)


@dataclass
class EquationBlock:
    table_index: int
    text: str
    head: str
    form: str | None
    form_reason: str | None
    mentioned: set[str] = field(default_factory=set)


class NistCorrelationExtractor:
    id = EXTRACTOR_ID

    def supports(self, raw) -> bool:
        url = raw.url or ""
        return raw.source_id == "nist_trc" or "trc.nist.gov" in url

    def extract(self, raw, data: bytes, material: MaterialInfo) -> ExtractionOutcome:
        root = parse_html(data)
        context = Context.build(raw, material, self.id)
        page_name, uns = _page_identity(root)
        tables = [(index, table) for index, table in enumerate(root.iter("table"))]
        blocks = _equation_blocks(tables)
        correlations: list[Correlation] = []
        notes: list[str] = []
        for index, table in tables:
            if "properties" not in (table.get("class") or ""):
                continue
            rows = [
                [flatten_text(cell) for cell in row.xpath("./th|./td")]
                for row in _direct_rows(table)
            ]
            correlations.extend(
                _correlations_from_table(
                    rows,
                    table_index=index,
                    context=context,
                    blocks=blocks,
                    properties_tables=_properties_table_indexes(tables),
                )
            )
        if not correlations:
            from matkit.errors import ExtractionError

            raise ExtractionError(
                "no curve-fit table was found in this NIST page",
                hint="`table.properties` に UNITS 行と係数行がある形式のページだけを対象にしている",
            )
        notes.append(f"extracted {len(correlations)} curve-fit columns")
        if not page_name and not uns:
            notes.append("the page header did not state the material name")
        extracted_material = None
        if page_name or uns:
            extracted_material = MaterialInfo(
                name=page_name or material.name,
                key=material.key,
                uns=uns,
                notes=[
                    f"material identity as stated by NIST: {page_name or 'unknown'}"
                    + (f" (UNS {uns})" if uns else "")
                ],
            )
        notes.append(
            "curve-fit coefficients are not property values; "
            "use `matkit evaluate` to compute values at a temperature"
        )
        return ExtractionOutcome(
            extractor=self.id,
            properties=[],
            correlations=correlations,
            material=extracted_material,
            notes=notes,
        )


# --- ページ構造 ---


def _page_identity(root: lxml_html.HtmlElement) -> tuple[str | None, str | None]:
    for heading in root.xpath("//h1"):
        text = " ".join(heading.text_content().split())
        match = _HEADER_RE.search(text)
        if match:
            return match.group("name").strip(), (match.group("uns") or "").strip() or None
    return None, None


def _properties_table_indexes(tables) -> list[int]:
    return [index for index, table in tables if "properties" in (table.get("class") or "")]


def _equation_blocks(tables) -> list[EquationBlock]:
    blocks: list[EquationBlock] = []
    for index, table in tables:
        if (table.get("class") or "") != "equation":
            continue
        text = " ".join(" ".join(table.itertext()).split())
        if not text:
            continue
        blocks.append(_block(index, text))
    return blocks


def _block(table_index: int, text: str) -> EquationBlock:
    head = _block_head(text)
    form, reason = _recognize_form(text)
    return EquationBlock(
        table_index=table_index,
        text=text,
        head=head,
        form=form,
        form_reason=reason,
        mentioned=_mentioned_properties(head),
    )


def _block_head(text: str) -> str:
    lowered = text.lower()
    cuts = [
        lowered.find(token)
        for token in ("curve fit equation", "equation of the form")
        if lowered.find(token) > 0
    ]
    if cuts:
        return text[: min(cuts)].strip()
    return ""


def _mentioned_properties(head: str) -> set[str]:
    """式ブロックの見出しに現れる物性キーを返す。"""
    if not head:
        return set()
    from matkit.config import load_property_aliases

    aliases = load_property_aliases().get("aliases", {})
    text = normalize_label(head)
    found: set[str] = set()
    for label, key in aliases.items():
        if label and label in text:
            found.add(str(key))
    return found


def _recognize_form(text: str) -> tuple[str | None, str | None]:
    """式の形を認識する。**評価できる形だけ**を返す。"""
    lowered = text.lower()
    if re.search(r"log\s*10\s*k\s*=\s*\(", lowered) and ")/(1 + b" in lowered:
        return "log10_rational_sqrt", None
    if re.search(r"log\s*10\s*[yk]\s*=\s*a\s*\+\s*b\s*\(\s*log\s*10\s*t", lowered) and (
        "i (log 10 t )" in lowered or "i (log 10 t)" in lowered
    ):
        return "log10_polynomial", None
    if "y = a + bt" in lowered:
        return None, (
            "the page states a piecewise polynomial in T; matkit does not evaluate it yet "
            "(coefficients are stored as-is)"
        )
    return None, "the equation form stated on the page is not recognized by matkit"


# --- 物性表 ---


def _correlations_from_table(
    rows: list[list[str]],
    *,
    table_index: int,
    context: Context,
    blocks: list[EquationBlock],
    properties_tables: list[int],
) -> list[Correlation]:
    if len(rows) < 3 or len(rows[0]) < 2:
        return []
    header = rows[0]
    units_row: list[str] | None = None
    coefficients: dict[int, dict[str, str]] = {column: {} for column in range(1, len(header))}
    data_range: dict[int, TemperatureRange] = {}
    equation_range: dict[int, TemperatureRange] = {}
    low_range: dict[int, str] = {}
    high_range: dict[int, str] = {}
    fit_error: dict[int, str] = {}
    ignored: list[str] = []

    for row in rows[1:]:
        label = row[0].strip() if row else ""
        normalized = label.lower().strip(". ")
        if units_row is None and "unit" in normalized:
            units_row = row
            continue
        if _SYMBOL_RE.match(normalized):
            symbol = normalized[0]
            for column in range(1, min(len(row), len(header))):
                cell = row[column].strip()
                if cell:
                    coefficients[column][symbol] = cell
            continue
        if "low range" in normalized:
            for column in range(1, min(len(row), len(header))):
                low_range[column] = row[column]
            continue
        if "high range" in normalized:
            for column in range(1, min(len(row), len(header))):
                high_range[column] = row[column]
            continue
        if "data range" in normalized:
            for column in range(1, min(len(row), len(header))):
                data_range[column] = parse_temperature_range(row[column])
            continue
        if "equation range" in normalized:
            for column in range(1, min(len(row), len(header))):
                equation_range[column] = parse_temperature_range(row[column])
            continue
        if "curve fit" in normalized:
            for column in range(1, min(len(row), len(header))):
                fit_error[column] = row[column]
            continue
        if label:
            ignored.append(label)

    for column in range(1, len(header)):
        if low_range.get(column) or high_range.get(column):
            data_range.setdefault(
                column,
                TemperatureRange(
                    low=_temperature_value(low_range.get(column)),
                    high=_temperature_value(high_range.get(column)),
                    raw=f"{low_range.get(column, '')}-{high_range.get(column, '')}".strip("-"),
                ),
            )

    correlations: list[Correlation] = []
    for column in range(1, len(header)):
        name_raw = header[column].strip()
        if not name_raw:
            continue
        symbol_map = coefficients.get(column, {})
        if not symbol_map:
            continue
        key, _ = map_property(_strip_variant(name_raw), context)
        unit, unit_raw, scale, unit_notes = parse_correlation_unit(
            units_row[column] if units_row and column < len(units_row) else ""
        )
        form, form_reason = _attribute_form(
            key=key,
            table_index=table_index,
            blocks=blocks,
            properties_tables=properties_tables,
        )
        notes = list(unit_notes)
        if ignored:
            notes.append("rows ignored while parsing: " + ", ".join(dict.fromkeys(ignored)))
        if key is None:
            notes.append(
                "unmapped property: no canonical property key is registered for this label"
            )
        same_name = (
            [other for other in range(1, len(header)) if header[other].strip() == name_raw]
            if name_raw
            else []
        )
        if len(same_name) > 1:
            notes.append(
                "another column has the same property name; they differ only in their "
                "temperature range, so check `data_range` before using a value"
            )
        unit_cell = units_row[column] if units_row and column < len(units_row) else ""
        correlations.append(
            Correlation(
                id=(
                    f"{(context.material.key or slugify(context.material.name))}:"
                    f"{key or slugify(normalize_label(name_raw))}:"
                    f"corr{column}:{context.raw.raw_id.replace('raw-', '')}"
                ),
                property=key,
                name_raw=name_raw,
                variant=_variant_of(name_raw),
                unit=unit,
                unit_raw=unit_raw,
                coefficient_scale=scale,
                coefficients=[
                    Coefficient(symbol=symbol, value=value, numeric=_is_numeric(value))
                    for symbol, value in sorted(symbol_map.items())
                ],
                data_range=data_range.get(column),
                equation_range=equation_range.get(column) or data_range.get(column),
                curve_fit_error=fit_error.get(column) or None,
                equation_text=_equation_text_for(
                    table_index=table_index,
                    key=key,
                    blocks=blocks,
                    properties_tables=properties_tables,
                ),
                form=form,
                form_reason=form_reason,
                provenance=Provenance(
                    raw_id=context.raw.raw_id,
                    raw_sha256=context.raw.sha256,
                    source_id=context.raw.source_id,
                    url=context.raw.url,
                    record=context.raw.record,
                    retrieved_at=context.raw.retrieved_at,
                    license=context.license,
                    extractor=context.extractor,
                    locator=locator(
                        "html-table-cell",
                        {
                            "table": table_index,
                            "column": column,
                            "header": name_raw,
                            "units_row": units_row[column]
                            if units_row and column < len(units_row)
                            else None,
                            "coefficients": sorted(symbol_map),
                        },
                        excerpt=(
                            f"{name_raw} [{unit_cell}] "
                            + ", ".join(
                                f"{symbol}={value}" for symbol, value in sorted(symbol_map.items())
                            )
                        ),
                    ),
                    citation=_citation(context),
                ),
                notes=notes,
            )
        )
    return correlations


def _attribute_form(
    *,
    key: str | None,
    table_index: int,
    blocks: list[EquationBlock],
    properties_tables: list[int],
) -> tuple[str | None, str | None]:
    if key is None:
        return None, "the property has no canonical key, so no equation can be attributed"
    covering: list[EquationBlock] = []
    for block in blocks:
        if block.mentioned:
            if key in block.mentioned:
                covering.append(block)
            continue
        owner = _owner_table(block.table_index, properties_tables)
        if owner == table_index:
            covering.append(block)
    if not covering:
        return None, "the page has no equation block for this column"
    if len(covering) > 1:
        return None, f"ambiguous: {len(covering)} equation blocks apply to this column"
    block = covering[0]
    return block.form, block.form_reason


def _owner_table(block_table_index: int, properties_tables: list[int]) -> int | None:
    before = [index for index in properties_tables if index < block_table_index]
    return before[-1] if before else None


def _equation_text_for(
    *,
    table_index: int,
    key: str | None,
    blocks: list[EquationBlock],
    properties_tables: list[int],
) -> str | None:
    if key is None:
        return None
    covering: list[EquationBlock] = []
    for block in blocks:
        if block.mentioned:
            if key in block.mentioned:
                covering.append(block)
        elif _owner_table(block.table_index, properties_tables) == table_index:
            covering.append(block)
    return covering[0].text if len(covering) == 1 else None


# --- 単位・範囲・名前 ---


def parse_correlation_unit(text: str) -> tuple[str | None, str | None, str | None, list[str]]:
    """``W/(m-K)``、``10 -6 /K`` のような単位表記を解釈する。

    ``10 -6 /K`` は「式の値 ×10⁻⁶ /K」を意味するため、単位と係数を分けて返す。
    """
    notes: list[str] = []
    raw = " ".join((text or "").split())
    if not raw:
        return None, None, None, ["the units row is empty for this column"]
    cleaned = raw
    lowered = cleaned.lower()
    if lowered.startswith("units:"):
        cleaned = cleaned.split(":", 1)[1].strip()
        lowered = cleaned.lower()
    cleaned = cleaned.replace("•", "*").replace("·", "*").replace("⋅", "*").replace("−", "-")

    scale_match = _SCALE_RE.match(cleaned)
    if scale_match:
        exponent = int(scale_match.group(1).replace("+", ""))
        rest = scale_match.group("rest").strip()
        scale = f"1e{exponent}"
        unit = "1" if not rest else _normalize_unit_expression(rest)
        notes.append(f"the value is expressed as (curve-fit value) x 10^{exponent} {rest or '1'}")
        if unit is None:
            notes.append(f"the scale-adjusted unit could not be parsed: {raw!r}")
            return None, raw, scale, notes
        return unit, raw, scale, notes

    unit = _normalize_unit_expression(cleaned)
    if unit is None:
        notes.append(f"the unit text could not be parsed as a unit expression: {raw!r}")
    return unit, raw, None, notes


def _normalize_unit_expression(text: str) -> str | None:
    candidate = text.strip()
    if candidate.lower() in {"unitless", "1", "-"}:
        return "1"
    candidate = _DASH_PRODUCT_RE.sub("*", candidate)
    if candidate.startswith("/"):
        candidate = "1" + candidate
    if not looks_like_unit(candidate):
        return None
    return candidate


def parse_temperature_range(text: str) -> TemperatureRange | None:
    raw = " ".join((text or "").split())
    if not raw:
        return None
    match = _RANGE_RE.match(raw)
    if match:
        return TemperatureRange(low=match.group("low"), high=match.group("high"), raw=raw)
    single = _temperature_value(raw)
    if single is not None:
        return TemperatureRange(low=single, high=single, raw=raw)
    return TemperatureRange(raw=raw)


def _temperature_value(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = text.strip().rstrip("Kk").strip()
    if re.fullmatch(r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)", cleaned):
        return cleaned
    return None


def _is_numeric(value: str) -> bool:
    return bool(re.fullmatch(r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?", value.strip()))


def _strip_variant(name: str) -> str:
    return _VARIANT_RE.match(name).group("name").strip() if _VARIANT_RE.match(name) else name


def _variant_of(name: str) -> dict[str, str]:
    match = _VARIANT_RE.match(name)
    if not match:
        return {}
    return {match.group("key"): match.group("value")}


def _citation(context: Context) -> str:
    parts = [context.raw.source_label]
    if context.raw.record:
        parts.append(context.raw.record)
    if context.raw.url:
        parts.append(context.raw.url)
    return " - ".join(parts[:2]) + (f", {context.raw.url}" if context.raw.url else "")
