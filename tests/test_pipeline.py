"""抽出 → 正規化 → 検証の一連の流れ（Go 製 `unit` がある環境で実行）。"""

from __future__ import annotations

import pytest

from matkit.documents import document_from_extraction
from matkit.errors import ToolError
from matkit.extract import extract
from matkit.models import MaterialDocument, MaterialInfo, RawRecord
from matkit.normalize import normalize_document
from matkit.unit_cli import UnitBridge
from matkit.validate import check_document

COPPER = MaterialInfo(name="Copper", key="copper", aliases=["Cu"], symbol="Cu")


@pytest.fixture(scope="module")
def bridge() -> UnitBridge:
    try:
        instance = UnitBridge.discover()
        instance.probe()
    except ToolError as exc:  # pragma: no cover - 環境依存
        pytest.skip(f"unit CLI is unavailable: {exc.message}")
    return instance


@pytest.fixture()
def document(wiki_raw: RawRecord, wikipedia_copper_bytes: bytes) -> MaterialDocument:
    outcome = extract(wiki_raw, wikipedia_copper_bytes, COPPER)
    return document_from_extraction(wiki_raw, outcome, COPPER)


def _by_key(document: MaterialDocument, key: str):
    records = document.property_by_key(key)
    assert records, f"{key} is missing"
    return records[0]


def test_document_keeps_extracted_and_normalized_values(
    document: MaterialDocument, bridge: UnitBridge
) -> None:
    normalize_document(document, bridge)
    density = _by_key(document, "density")
    # 変換前の値はそのまま残す。
    assert density.value.values == ["8.935"]
    assert density.value.unit == "g/cm^3"
    # 変換後の値は unit の出力（十進文字列）をそのまま保持する。
    assert density.normalized is not None
    assert density.normalized.values == ["8935"]
    assert density.normalized.unit == "kg/m^3"
    assert density.status == "normalized"


@pytest.mark.parametrize(
    ("key", "values", "unit"),
    [
        ("melting_point", ["1357.77"], "K"),
        ("thermal_expansion", ["0.00001664"], "1/K"),
        ("thermal_conductivity", ["401"], "W/(m*K)"),
        ("poisson_ratio", ["0.34"], "1"),
        ("youngs_modulus", ["110000000000", "128000000000"], "Pa"),
        ("shear_modulus", ["48000000000"], "Pa"),
        ("bulk_modulus", ["140000000000"], "Pa"),
        ("specific_heat", ["384.603"], "J/(kg*K)"),
    ],
)
def test_normalized_values(
    document: MaterialDocument, bridge: UnitBridge, key: str, values: list[str], unit: str
) -> None:
    normalize_document(document, bridge)
    normalized = _by_key(document, key).normalized
    assert normalized is not None, f"{key} was not normalized"
    assert normalized.values == values
    assert normalized.unit == unit


def test_unmapped_properties_are_not_normalized(
    document: MaterialDocument, bridge: UnitBridge
) -> None:
    normalize_document(document, bridge)
    for record in document.properties:
        if record.property is None:
            assert record.normalized is None
            assert record.normalization_error is None


def test_normalization_records_the_tool_fingerprint(
    document: MaterialDocument, bridge: UnitBridge
) -> None:
    normalize_document(document, bridge)
    normalized = _by_key(document, "density").normalized
    assert normalized is not None
    assert normalized.tool.name == "unit"
    assert normalized.tool.catalog_sha256
    assert normalized.request["value"] == "8.935 g/cm^3"
    assert normalized.request["property"] == "density"


def test_target_unit_can_be_changed(document: MaterialDocument, bridge: UnitBridge) -> None:
    normalize_document(document, bridge, to_unit="N/mm^2")
    youngs = _by_key(document, "youngs_modulus").normalized
    assert youngs is not None
    assert youngs.unit == "N/mm^2"
    assert youngs.values == ["110000", "128000"]
    assert youngs.target_unit == "N/mm^2"


def test_check_reports_warnings_but_no_errors(
    document: MaterialDocument, bridge: UnitBridge
) -> None:
    normalize_document(document, bridge)
    check_document(document, bridge.property_table())
    report = document.report
    assert report is not None
    assert report.errors == 0
    codes = {issue.code for issue in report.issues}
    assert "condition_missing" in codes
    assert "unmapped_property" in codes
    # 値は原文どおりで、推測補完していない。
    assert all(record.status == "validated" for record in document.properties)


def test_dimension_mismatch_is_an_error(wiki_raw: RawRecord, bridge: UnitBridge) -> None:
    """密度として GPa を渡すと `unit` が次元不一致で拒否し、check が error にする。"""
    from matkit.models import PropertyRecord
    from tests.conftest import record_factory

    record: PropertyRecord = record_factory(unit="GPa")
    document = MaterialDocument(
        material=COPPER,
        properties=[record],
        raws=[],
        generator={"name": "matkit", "version": "0.1.0"},
    )
    normalize_document(document, bridge)
    assert record.normalized is None
    assert record.normalization_error is not None
    assert record.normalization_error.code == "dimension_mismatch"
    check_document(document, bridge.property_table())
    assert document.report is not None
    assert document.report.errors >= 1
    assert any(issue.code == "unit_dimension_mismatch" for issue in document.report.issues)


def test_normalization_is_deterministic(
    wiki_raw: RawRecord, wikipedia_copper_bytes: bytes, bridge: UnitBridge
) -> None:
    def run() -> list[dict]:
        outcome = extract(wiki_raw, wikipedia_copper_bytes, COPPER)
        document = document_from_extraction(wiki_raw, outcome, COPPER)
        normalize_document(document, bridge)
        return [
            record.normalized.model_dump() for record in document.properties if record.normalized
        ]

    assert run() == run()
