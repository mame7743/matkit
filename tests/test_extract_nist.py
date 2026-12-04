"""NIST 低温物性ページ（曲線フィット係数）の抽出。"""

from __future__ import annotations

from matkit.extract import extract
from matkit.models import MaterialInfo, RawRecord

COPPER = MaterialInfo(name="Copper", key="copper", aliases=["Cu"], symbol="Cu")
SS304 = MaterialInfo(name="304 Stainless Steel", key="stainless-304")


def _extract(raw: RawRecord, data: bytes, material: MaterialInfo):
    return extract(raw, data, material)


def _by_key(correlations, key):
    return [correlation for correlation in correlations if correlation.property == key]


def test_copper_coefficients_are_extracted(nist_copper_raw: RawRecord, scene=None) -> None:
    from tests.conftest import load_nist_copper

    outcome = _extract(nist_copper_raw, load_nist_copper(), COPPER)
    assert outcome.extractor == "nist-cryo-correlation/0.1.0"
    assert len(outcome.correlations) == 7
    # 物性値ではなく相関式なので、物性値レコードは作らない。
    assert outcome.properties == []

    conductivity = _by_key(outcome.correlations, "thermal_conductivity")
    assert len(conductivity) == 5
    assert [c.variant["RRR"] for c in conductivity] == ["50", "100", "150", "300", "500"]
    assert all(c.unit == "W/(m*K)" for c in conductivity)
    assert all(c.form == "log10_rational_sqrt" for c in conductivity)
    assert all(c.equation_range.low == "4" and c.equation_range.high == "300" for c in conductivity)

    first = conductivity[0]
    assert first.coefficient_scale is None
    assert first.unit_raw == "W/(m-K)"
    assert {c.symbol: c.value for c in first.coefficients}["a"] == "1.8743"
    assert first.curve_fit_error == "2"
    assert first.provenance.locator.kind == "html-table-cell"
    assert first.provenance.locator.detail["column"] == 1
    assert "log 10 k" in (first.equation_text or "")

    heat = _by_key(outcome.correlations, "specific_heat")[0]
    assert heat.unit == "J/(kg*K)"
    assert heat.form == "log10_polynomial"
    assert heat.curve_fit_error == "10 (T < 15K); 5 (T ≥ 15K)"


def test_copper_expansion_scale_is_separated_from_the_unit(
    nist_copper_raw: RawRecord,
) -> None:
    from tests.conftest import load_nist_copper

    outcome = _extract(nist_copper_raw, load_nist_copper(), COPPER)
    expansion = _by_key(outcome.correlations, "thermal_expansion")[0]
    # 原文は "10 -6 /K"。単位は 1/K、値の係数は 1e-6 として分けて保持する。
    assert expansion.unit == "1/K"
    assert expansion.unit_raw.startswith("10")
    assert expansion.coefficient_scale == "1e-6"
    assert expansion.form == "log10_polynomial"
    assert any("x 10^-6" in note for note in expansion.notes)


def test_copper_material_identity_comes_from_the_page_header(
    nist_copper_raw: RawRecord,
) -> None:
    from tests.conftest import load_nist_copper

    outcome = _extract(nist_copper_raw, load_nist_copper(), COPPER)
    assert outcome.material is not None
    assert outcome.material.name == "OFHC Copper"
    assert outcome.material.uns == "C10100/C10200"


def test_equation_attribution_by_property_mention(nist_ss304_raw: RawRecord) -> None:
    from tests.conftest import load_nist_ss304

    outcome = _extract(nist_ss304_raw, load_nist_ss304(), SS304)
    assert _by_key(outcome.correlations, "thermal_conductivity")[0].form == "log10_polynomial"
    assert _by_key(outcome.correlations, "specific_heat")[0].form == "log10_polynomial"

    # ヤング率と線膨張は区分多項式。matkit は係数だけ保存し、評価はしない。
    for correlation in _by_key(outcome.correlations, "youngs_modulus") + _by_key(
        outcome.correlations, "thermal_expansion"
    ):
        assert correlation.form is None
        assert "piecewise" in (correlation.form_reason or "")
        assert correlation.coefficients


def test_unsupported_units_are_kept_but_not_usable(nist_ss304_raw: RawRecord) -> None:
    from tests.conftest import load_nist_ss304

    outcome = _extract(nist_ss304_raw, load_nist_ss304(), SS304)
    expansion = _by_key(outcome.correlations, "thermal_expansion")[0]
    assert expansion.unit is None
    assert expansion.unit_raw and "L" in expansion.unit_raw
    assert any("could not be parsed" in note for note in expansion.notes)


def test_duplicate_column_names_are_flagged(nist_ss304_raw: RawRecord) -> None:
    from tests.conftest import load_nist_ss304

    outcome = _extract(nist_ss304_raw, load_nist_ss304(), SS304)
    youngs = _by_key(outcome.correlations, "youngs_modulus")
    assert len(youngs) == 2
    assert all(
        any("same property name" in note for note in correlation.notes) for correlation in youngs
    )


def test_extraction_is_deterministic(nist_copper_raw: RawRecord) -> None:
    from tests.conftest import load_nist_copper

    first = _extract(nist_copper_raw, load_nist_copper(), COPPER)
    second = _extract(nist_copper_raw, load_nist_copper(), COPPER)
    assert [c.model_dump() for c in first.correlations] == [
        c.model_dump() for c in second.correlations
    ]


def test_a_stainless_page_is_not_treated_as_property_values(
    nist_ss304_raw: RawRecord,
) -> None:
    from tests.conftest import load_nist_ss304

    outcome = _extract(nist_ss304_raw, load_nist_ss304(), SS304)
    assert outcome.properties == []
    assert any("not property values" in note for note in outcome.notes)
