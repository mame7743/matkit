"""測定値テキストの解釈（表記の正規化・値と単位の分離）。"""

from __future__ import annotations

import pytest

from matkit.extract.quantity import (
    extract_parentheticals,
    looks_like_unit,
    measured_text,
    normalize_notation,
    normalize_unit_text,
    split_quantity,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("16.64×10⁻⁶ /K", "16.64e-6 /K"),
        ("N/mm²", "N/mm^2"),
        ("−40 °C", "-40 °C"),
        ("kg·m⁻³", "kg*m^-3"),
        ("401 W/(m⋅K)", "401 W/(m*K)"),
        ("1357.77 K \u200b(1084.62 °C)", "1357.77 K (1084.62 °C)"),
    ],
)
def test_normalize_notation(text: str, expected: str) -> None:
    assert normalize_notation(text) == expected


def test_normalize_notation_converts_scientific_notation() -> None:
    # "16.64×10⁻⁶" は 16.64e-6 として読める形にする（換算はしない）。
    assert split_quantity(normalize_notation("16.64×10⁻⁶/K")).values == ["16.64e-6"]


def test_normalize_unit_text_prefixes_one() -> None:
    assert normalize_unit_text("/K") == "1/K"
    assert normalize_unit_text(" g/cm³ ") == "g/cm^3"
    assert normalize_unit_text(None) is None


@pytest.mark.parametrize(
    ("text", "qualifier", "values", "unit"),
    [
        ("8.935 g/cm^3", "exact", ["8.935"], "g/cm^3"),
        ("0.34", "exact", ["0.34"], None),
        ("≥ 250 MPa", "gte", ["250"], "MPa"),
        ("~380 W/(m*K)", "approx", ["380"], "W/(m*K)"),
        ("190–210 GPa", "range", ["190", "210"], "GPa"),
        ("110-128 GPa", "range", ["110", "128"], "GPa"),
        ("-40 °C", "exact", ["-40"], "°C"),
        ("1,000 K", "exact", ["1000"], "K"),
        ("2.1E2 GPa", "exact", ["2.1E2"], "GPa"),
    ],
)
def test_split_quantity(text: str, qualifier: str, values: list[str], unit: str | None) -> None:
    quantity = split_quantity(text)
    assert quantity.qualifier == qualifier
    assert quantity.values == values
    assert quantity.unit == unit


@pytest.mark.parametrize(
    "text",
    [
        "7440-50-8",  # CAS 番号を範囲と誤認しない
        "2, 8, 18, 1",
        "1st: 745.5 kJ/mol 2nd: 1957.9 kJ/mol",
        "solid",
    ],
)
def test_split_quantity_does_not_invent_values(text: str) -> None:
    quantity = split_quantity(text)
    # 数値として切り出せても、単位が単位式でなければ採用しない判定に使う。
    assert not looks_like_unit(quantity.unit)


def test_unparsable_text_keeps_empty_values() -> None:
    quantity = split_quantity("solid")
    assert quantity.values == []
    assert quantity.unit is None


def test_measured_text_roundtrip() -> None:
    assert measured_text(split_quantity("≥ 250 MPa")) == "250 MPa"
    assert measured_text(split_quantity("190–210 GPa")) == "190–210 GPa"
    assert measured_text(split_quantity("0.34")) == "0.34"


def test_parenthetical_condition() -> None:
    main, conditions, notes = extract_parentheticals("8.935 g/cm^3 (at 20 °C)")
    assert main == "8.935 g/cm^3"
    assert notes == []
    assert len(conditions) == 1
    condition = conditions[0]
    assert condition.name == "temperature"
    assert condition.quantity is not None
    assert condition.quantity.values == ["20"]
    assert condition.quantity.unit == "°C"


def test_parenthetical_alternate_units_are_notes_not_values() -> None:
    main, conditions, notes = extract_parentheticals("1357.77 K (1084.62 °C, 1984.32 °F)")
    assert main == "1357.77 K"
    assert conditions == []
    assert notes and "alternate value" in notes[0]


def test_parenthetical_unit_group_is_kept_in_the_unit() -> None:
    main, conditions, notes = extract_parentheticals("401 W/(m*K)")
    assert main == "401 W/(m*K)"
    assert conditions == []
    assert notes == []


def test_parenthetical_reference_condition() -> None:
    _, conditions, _ = extract_parentheticals("3810 m/s (at r.t.)")
    assert conditions[0].text == "at r.t."
    assert conditions[0].quantity is None
