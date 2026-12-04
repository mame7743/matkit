"""2 つの収集元の値を突き合わせる（比較機能の土台）。

Wikipedia（測定値 401 W/(m*K)）と NIST（曲線フィット RRR=300、適合誤差 1%）は
独立した出典。ここでは平均を取らず、**差が資料の適合誤差の範囲に収まるか**だけを見る。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from matkit.correlate import evaluate_correlation
from matkit.documents import document_from_extraction
from matkit.errors import ToolError
from matkit.extract import extract
from matkit.models import MaterialInfo
from matkit.normalize import normalize_document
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


def _wikipedia_values(wiki_raw, data, bridge) -> dict[str, Decimal]:
    outcome = extract(wiki_raw, data, COPPER)
    document = document_from_extraction(wiki_raw, outcome, COPPER)
    normalize_document(document, bridge)
    values: dict[str, Decimal] = {}
    for record in document.properties:
        if record.property and record.normalized and len(record.normalized.values) == 1:
            values[record.property] = Decimal(record.normalized.values[0])
    return values


def _nist_value(nist_raw, data, key: str, temperature: str, variant: str | None = None) -> Decimal:
    outcome = extract(nist_raw, data, COPPER)
    for correlation in outcome.correlations:
        if correlation.property != key:
            continue
        if variant is not None and correlation.variant.get("RRR") != variant:
            continue
        return Decimal(evaluate_correlation(correlation, temperature))
    raise AssertionError(f"correlation not found: {key}/{variant}")


def _relative_difference(a: Decimal, b: Decimal) -> Decimal:
    return abs(a - b) / max(abs(a), abs(b))


def test_thermal_conductivity_agrees_within_the_fit_error(
    wiki_raw, wikipedia_copper_bytes, nist_copper_raw, bridge
) -> None:
    from tests.conftest import load_nist_copper

    wikipedia = _wikipedia_values(wiki_raw, wikipedia_copper_bytes, bridge)
    nist = _nist_value(nist_copper_raw, load_nist_copper(), "thermal_conductivity", "300", "300")

    assert "thermal_conductivity" in wikipedia
    wikipedia_value = wikipedia["thermal_conductivity"]
    # Wikipedia: 401 W/(m*K)（20 °C）。NIST RRR=300 の 300 K は 397.87、適合誤差 1%。
    assert _relative_difference(wikipedia_value, nist) < Decimal("0.02")


def test_specific_heat_agrees_within_the_fit_error(
    wiki_raw, wikipedia_copper_bytes, nist_copper_raw, bridge
) -> None:
    from tests.conftest import load_nist_copper

    wikipedia = _wikipedia_values(wiki_raw, wikipedia_copper_bytes, bridge)
    nist = _nist_value(nist_copper_raw, load_nist_copper(), "specific_heat", "300")
    # Wikipedia: 384.603 J/(kg*K)、NIST の適合誤差は 5%（300 K）。
    assert _relative_difference(wikipedia["specific_heat"], nist) < Decimal("0.05")


def test_thermal_expansion_agrees_within_the_fit_error(
    wiki_raw, wikipedia_copper_bytes, nist_copper_raw, bridge
) -> None:
    from tests.conftest import load_nist_copper

    wikipedia = _wikipedia_values(wiki_raw, wikipedia_copper_bytes, bridge)
    nist = _nist_value(nist_copper_raw, load_nist_copper(), "thermal_expansion", "300")
    # Wikipedia: 16.64e-6 1/K、NIST の適合誤差は 5%（300 K）。
    assert _relative_difference(wikipedia["thermal_expansion"], nist) < Decimal("0.05")


def test_the_two_sources_disagree_where_physics_says_they_should(
    wiki_raw, wikipedia_copper_bytes, nist_copper_raw, bridge
) -> None:
    """RRR=50（低純度）は室温でも 392 W/(m*K) で、Wikipedia の 401 とは 2% 以上離れる。

    平均して 1 つにせず、条件（RRR）を添えて両方を残すべきことの確認。
    """
    from tests.conftest import load_nist_copper

    wikipedia = _wikipedia_values(wiki_raw, wikipedia_copper_bytes, bridge)
    low_purity = _nist_value(
        nist_copper_raw, load_nist_copper(), "thermal_conductivity", "300", "50"
    )
    assert _relative_difference(wikipedia["thermal_conductivity"], low_purity) > Decimal("0.015")
    assert low_purity < wikipedia["thermal_conductivity"]
