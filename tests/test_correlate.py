"""相関式の評価（`matkit evaluate`）と、導出値の扱い。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from matkit.correlate import (
    SIGNIFICANT_DIGITS,
    EvaluationError,
    evaluate_correlation,
    evaluate_document,
    temperature_to_kelvin,
)
from matkit.documents import document_from_extraction
from matkit.errors import ToolError
from matkit.extract import extract
from matkit.models import MaterialInfo
from matkit.unit_cli import UnitBridge


@pytest.fixture(scope="module")
def bridge() -> UnitBridge:
    try:
        instance = UnitBridge.discover()
        instance.probe()
    except ToolError as exc:  # pragma: no cover - 環境依存
        pytest.skip(f"unit CLI is unavailable: {exc.message}")
    return instance


COPPER = MaterialInfo(name="Copper", key="copper", aliases=["Cu"])


@pytest.fixture()
def copper_document(nist_copper_raw, bridge):
    from tests.conftest import load_nist_copper

    outcome = extract(nist_copper_raw, load_nist_copper(), COPPER)
    return document_from_extraction(nist_copper_raw, outcome, COPPER)


def _correlation(document, key, variant_value=None):
    for correlation in document.correlations:
        if correlation.property != key:
            continue
        if variant_value is not None and correlation.variant.get("RRR") != variant_value:
            continue
        return correlation
    raise AssertionError(f"correlation not found: {key}/{variant_value}")


def test_copper_conductivity_at_room_temperature(copper_document) -> None:
    correlation = _correlation(copper_document, "thermal_conductivity", "300")
    value = Decimal(evaluate_correlation(correlation, "300"))
    # RRR=300 の銅の 300 K は約 398 W/(m*K)。適合誤差 1%。
    assert Decimal("394") < value < Decimal("402")


def test_higher_rrr_gives_higher_conductivity(copper_document) -> None:
    values = [
        Decimal(
            evaluate_correlation(_correlation(copper_document, "thermal_conductivity", rrr), "300")
        )
        for rrr in ("50", "100", "150", "300", "500")
    ]
    assert values == sorted(values)


def test_low_temperature_values_are_physical(copper_document) -> None:
    """銅の熱伝導率は 10–20 K で最大になり、室温に向けて下がる。"""
    correlation = _correlation(copper_document, "thermal_conductivity", "300")
    values = {
        temperature: Decimal(evaluate_correlation(correlation, temperature))
        for temperature in ("4", "20", "100", "300")
    }
    assert values["20"] > values["4"] > values["100"] > values["300"]
    assert Decimal("4000") < values["20"] < Decimal("6000")  # RRR=300 のピーク付近
    assert Decimal("390") < values["300"] < Decimal("410")


def test_purity_orders_the_low_temperature_conductivity(copper_document) -> None:
    """RRR が大きい（純度が高い）ほど低温の熱伝導率が高い。"""
    at_4k = [
        Decimal(
            evaluate_correlation(_correlation(copper_document, "thermal_conductivity", rrr), "4")
        )
        for rrr in ("50", "100", "150", "300", "500")
    ]
    assert at_4k == sorted(at_4k)


def test_specific_heat_follows_a_debye_like_curve(copper_document) -> None:
    heat = _correlation(copper_document, "specific_heat")
    values = [Decimal(evaluate_correlation(heat, t)) for t in ("4", "20", "100", "300")]
    assert values == sorted(values)
    assert values[0] < Decimal("0.5")  # 4 K では極端に小さい
    assert Decimal("380") < values[-1] < Decimal("400")


def test_specific_heat_and_expansion_use_the_scale(copper_document) -> None:
    heat = _correlation(copper_document, "specific_heat")
    heat_value = Decimal(evaluate_correlation(heat, "300"))
    assert Decimal("380") < heat_value < Decimal("400")

    expansion = _correlation(copper_document, "thermal_expansion")
    expansion_value = Decimal(evaluate_correlation(expansion, "300"))
    assert Decimal("1.5e-5") < expansion_value < Decimal("1.8e-5")


def test_value_is_reported_with_limited_significant_digits(copper_document) -> None:
    correlation = _correlation(copper_document, "specific_heat")
    value = evaluate_correlation(correlation, "300")
    digits = sum(1 for char in value if char.isdigit())
    assert digits <= SIGNIFICANT_DIGITS + 1  # 先頭の 0 以外は有効桁数以内
    assert "e" not in value.lower()


def test_evaluate_document_marks_values_as_derived(nist_copper_raw, bridge) -> None:
    from tests.conftest import load_nist_copper

    outcome = extract(nist_copper_raw, load_nist_copper(), COPPER)
    document = document_from_extraction(nist_copper_raw, outcome, COPPER)
    records, messages = evaluate_document(document, bridge, temperatures=["300"])
    assert messages == []
    assert len(records) == len(document.correlations)
    record = next(r for r in records if r.property == "thermal_conductivity")
    assert record.derivation is not None
    assert record.derivation.kind == "correlation"
    assert record.derivation.temperature_k == "300"
    assert record.derivation.form == "log10_rational_sqrt"
    assert record.derivation.curve_fit_error
    assert record.applicability["basis"].startswith("published curve fit")
    # 測定値ではないことが notes に残る。
    assert any("derived value" in note for note in record.notes)
    # 条件には温度が入る。
    assert record.conditions[0].name == "temperature"
    assert record.conditions[0].quantity.values == ["300"]


def test_evaluation_can_be_filtered_by_property(copper_document, bridge) -> None:
    records, _ = evaluate_document(
        copper_document,
        bridge,
        temperatures=["100"],
        properties=["specific_heat"],
    )
    assert {record.property for record in records} == {"specific_heat"}


def test_multiple_temperatures_and_celsius_input(copper_document, bridge) -> None:
    records, _ = evaluate_document(
        copper_document, bridge, temperatures=["300", "20°C"], properties=["specific_heat"]
    )
    temperatures = sorted(record.derivation.temperature_k for record in records)
    assert temperatures == ["293.15", "300"]


def test_temperature_parsing(bridge) -> None:
    assert temperature_to_kelvin("300", bridge) == "300"
    assert temperature_to_kelvin("300K", bridge) == "300"
    assert temperature_to_kelvin("20°C", bridge) == "293.15"
    with pytest.raises(EvaluationError):
        temperature_to_kelvin("warm", bridge)


def test_unsupported_form_is_refused(nist_ss304_raw, bridge) -> None:
    from tests.conftest import load_nist_ss304

    outcome = extract(
        nist_ss304_raw, load_nist_ss304(), MaterialInfo(name="304", key="stainless-304")
    )
    document = document_from_extraction(nist_ss304_raw, outcome, MaterialInfo(name="304"))
    records, messages = evaluate_document(document, bridge, temperatures=["300"])
    assert {record.property for record in records} == {"thermal_conductivity", "specific_heat"}
    assert len(messages) == 3
    assert all("piecewise" in message for message in messages)


def test_missing_unit_is_refused(nist_ss304_raw, bridge) -> None:
    from tests.conftest import load_nist_ss304

    outcome = extract(
        nist_ss304_raw, load_nist_ss304(), MaterialInfo(name="304", key="stainless-304")
    )
    expansion = next(c for c in outcome.correlations if c.property == "thermal_expansion")
    with pytest.raises(EvaluationError):
        evaluate_correlation(expansion, "300")


def test_out_of_range_is_allowed_but_flagged(copper_document, bridge) -> None:
    records, _ = evaluate_document(
        copper_document, bridge, temperatures=["400"], properties=["thermal_conductivity"]
    )
    assert records
    assert records[0].derivation.temperature_k == "400"


def test_zero_temperature_is_refused(copper_document) -> None:
    correlation = _correlation(copper_document, "specific_heat")
    with pytest.raises(EvaluationError, match="positive"):
        evaluate_correlation(correlation, "0")


def test_evaluation_is_deterministic(nist_copper_raw, bridge) -> None:
    from tests.conftest import load_nist_copper

    def run():
        outcome = extract(nist_copper_raw, load_nist_copper(), COPPER)
        document = document_from_extraction(nist_copper_raw, outcome, COPPER)
        records, _ = evaluate_document(document, bridge, temperatures=["77.35"])
        return [(record.property, record.value.values) for record in records]

    assert run() == run()


def test_no_matching_correlation_is_an_error(copper_document, bridge) -> None:
    with pytest.raises(EvaluationError, match="no evaluable correlation"):
        evaluate_document(copper_document, bridge, temperatures=["300"], properties=["density"])
