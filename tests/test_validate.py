"""検証（Check）の単体テスト。`unit` を呼ばずに表を固定して試す。"""

from __future__ import annotations

import pytest

from matkit.models import (
    Condition,
    Generator,
    MaterialDocument,
    MaterialInfo,
    NormalizationError,
    NormalizedValue,
    PropertyIssue,
    Quantity,
    ValidationResult,
    utc_now,
)
from matkit.validate import check_document
from tests.helpers import UNIT_PROPERTY_TABLE, record_factory

COPPER = MaterialInfo(name="Copper", key="copper")


def make_document(*records) -> MaterialDocument:
    return MaterialDocument(
        material=COPPER,
        properties=list(records),
        raws=[],
        generator=Generator(version="0.1.0"),
    )


def normalize(record, values=("8935",), unit="kg/m^3", qualifier="exact"):
    record.normalized = NormalizedValue(
        qualifier=qualifier,
        values=list(values),
        unit=unit,
        target_unit=unit,
    )
    record.status = "normalized"
    return record


def codes(document: MaterialDocument) -> list[str]:
    assert document.report is not None
    return [issue.code for issue in document.report.issues]


def test_valid_document_has_no_issues() -> None:
    condition = Condition(
        name="temperature",
        quantity=Quantity(qualifier="exact", values=["20"], unit="°C"),
        text="at 20 °C",
    )
    record = normalize(record_factory(conditions=[condition]))
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert document.report is not None
    assert document.report.errors == 0
    assert document.report.warnings == 0
    assert record.status == "validated"
    assert record.validation is not None
    assert record.validation.issues == []


def test_missing_provenance_is_an_error() -> None:
    record = normalize(record_factory(with_provenance=False))
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "provenance_missing" in codes(document)
    assert document.report is not None and document.report.errors >= 1


def test_unknown_license_is_a_warning() -> None:
    record = normalize(record_factory(license_id="unknown"))
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "license_unknown" in codes(document)
    assert document.report is not None and document.report.errors == 0


def test_not_normalized_is_an_error() -> None:
    document = make_document(record_factory())
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "not_normalized" in codes(document)


def test_unmapped_property_is_a_warning() -> None:
    record = normalize(record_factory(property_key=None, name_raw="Hardness"))
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "unmapped_property" in codes(document)
    assert document.report is not None and document.report.errors == 0


def test_unknown_property_key_is_an_error() -> None:
    record = normalize(record_factory(property_key="not_a_key"))
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "unknown_property_key" in codes(document)


def test_normalization_error_is_reported_as_error() -> None:
    record = record_factory()
    record.normalization_error = NormalizationError(
        code="dimension_mismatch", message="210 GPa is not density"
    )
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "unit_dimension_mismatch" in codes(document)


def test_range_needs_two_values() -> None:
    record = normalize(record_factory(), values=("110",), qualifier="range")
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "qualifier_values_mismatch" in codes(document)


def test_invalid_number_is_an_error() -> None:
    record = normalize(record_factory(), values=("eight",))
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "invalid_number" in codes(document)


def test_plausibility_range_is_a_warning() -> None:
    record = normalize(record_factory(), values=("0.5",))  # 0.5 kg/m^3 は金属として不自然
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "plausibility_range" in codes(document)
    assert document.report is not None and document.report.errors == 0


def test_condition_missing_is_a_warning() -> None:
    record = normalize(
        record_factory(property_key="thermal_conductivity", unit="W/(m*K)"),
        values=("401",),
        unit="W/(m*K)",
    )
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "condition_missing" in codes(document)


def test_non_canonical_unit_is_a_warning() -> None:
    record = normalize(record_factory(), values=("8.96",), unit="g/cm^3")
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "non_canonical_unit" in codes(document)


def test_conflicting_values_are_reported_not_averaged() -> None:
    first = normalize(record_factory())
    second = normalize(record_factory(), values=("8960",))
    second.id = "copper:density:0001:02"
    second.provenance.raw_id = "raw-ffffffffffffffff"
    document = make_document(first, second)
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "conflicting_values" in codes(document)
    assert "conflicting_values" in codes(document)


def test_empty_document_is_an_error() -> None:
    document = make_document()
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "missing_property_records" in codes(document)


def test_unsupported_schema_version_is_an_error() -> None:
    record = normalize(record_factory())
    document = make_document(record)
    document.schema_version = "9.9.9"
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "schema_version_unsupported" in codes(document)


def test_strict_flag_is_recorded() -> None:
    record = normalize(record_factory(license_id="unknown"))
    document = make_document(record)
    check_document(document, UNIT_PROPERTY_TABLE, strict=True)
    assert document.report is not None
    assert document.report.strict is True
    assert document.report.warnings >= 1


def test_property_issue_severities_are_separated() -> None:
    result = ValidationResult(
        checked_at=utc_now(),
        issues=[
            PropertyIssue(severity="error", code="a", message="a"),
            PropertyIssue(severity="warning", code="b", message="b"),
        ],
    )
    assert [issue.code for issue in result.errors] == ["a"]
    assert [issue.code for issue in result.warnings] == ["b"]


@pytest.mark.parametrize("severity", ["error", "warning", "info"])
def test_issue_severity_vocabulary(severity: str) -> None:
    issue = PropertyIssue(severity=severity, code="x", message="y")
    assert issue.severity == severity


# --- 相関式（曲線フィット）と導出値 ---


def _correlation(**overrides):
    from matkit.models import (
        Coefficient,
        Correlation,
        License,
        Locator,
        Provenance,
        TemperatureRange,
    )

    fields = {
        "id": "copper:thermal_conductivity:corr1:0000",
        "property": "thermal_conductivity",
        "name_raw": "Thermal Conductivity",
        "unit": "W/(m*K)",
        "unit_raw": "W/(m-K)",
        "coefficients": [Coefficient(symbol=symbol, value="1.0") for symbol in "abcdefghi"],
        "data_range": TemperatureRange(low="4", high="300", raw="4K-300K"),
        "equation_range": TemperatureRange(low="4", high="300", raw="4-300"),
        "form": "log10_polynomial",
        "provenance": Provenance(
            raw_id="raw-0000000000000000",
            raw_sha256="0" * 64,
            source_id="nist_trc",
            url="https://example.invalid/x",
            retrieved_at=utc_now(),
            license=License(id="public-domain-us-government"),
            extractor="nist-cryo-correlation/0.1.0",
            locator=Locator(kind="html-table-cell", detail={"column": 1}),
        ),
    }
    fields.update(overrides)
    return Correlation(**fields)


def test_valid_correlation_has_no_issues() -> None:
    document = MaterialDocument(
        material=COPPER,
        correlations=[_correlation()],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert document.report is not None
    assert document.report.errors == 0
    assert document.report.warnings == 0
    assert "correlations_only" in codes(document)


def test_correlation_without_unit_is_an_error() -> None:
    document = MaterialDocument(
        material=COPPER,
        correlations=[_correlation(unit=None, unit_raw="[(L-L)/L] x 10 5")],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "correlation_unit_missing" in codes(document)


def test_correlation_without_numeric_coefficients_is_an_error() -> None:
    from matkit.models import Coefficient

    document = MaterialDocument(
        material=COPPER,
        correlations=[
            _correlation(coefficients=[Coefficient(symbol="a", value="---", numeric=False)])
        ],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "correlation_coefficients_missing" in codes(document)


def test_correlation_without_form_is_a_warning() -> None:
    document = MaterialDocument(
        material=COPPER,
        correlations=[_correlation(form=None, form_reason="piecewise polynomial")],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "correlation_not_evaluable" in codes(document)
    assert document.report is not None and document.report.errors == 0


def test_correlation_without_range_is_a_warning() -> None:
    document = MaterialDocument(
        material=COPPER,
        correlations=[_correlation(data_range=None, equation_range=None)],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "correlation_range_missing" in codes(document)


def _derived_record(temperature: str = "300"):
    from matkit.models import Condition, Derivation

    record = record_factory(
        property_key="thermal_conductivity",
        values=["398"],
        unit="W/(m*K)",
        conditions=[
            Condition(
                name="temperature",
                quantity=Quantity(qualifier="exact", values=[temperature], unit="K"),
                text=f"T = {temperature} K",
            )
        ],
    )
    record.derivation = Derivation(
        correlation_id="copper:thermal_conductivity:corr1:0000",
        form="log10_polynomial",
        temperature_k=temperature,
    )
    normalize(record, values=("398",), unit="W/(m*K)")
    return record


def test_derivation_inside_the_range_is_fine() -> None:
    document = MaterialDocument(
        material=COPPER,
        properties=[_derived_record("300")],
        correlations=[_correlation()],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "derivation_outside_range" not in codes(document)


def test_derivation_outside_the_range_is_a_warning() -> None:
    document = MaterialDocument(
        material=COPPER,
        properties=[_derived_record("400")],
        correlations=[_correlation()],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "derivation_outside_range" in codes(document)
    assert document.report is not None and document.report.errors == 0


def test_derivation_of_a_missing_correlation_is_an_error() -> None:
    document = MaterialDocument(
        material=COPPER,
        properties=[_derived_record("300")],
        correlations=[],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "derivation_unknown_correlation" in codes(document)


def test_variants_are_not_reported_as_conflicting_values() -> None:
    first = _derived_record("300")
    second = _derived_record("300")
    second.id = "copper:thermal_conductivity:eval2:T300"
    first.applicability["rrr"] = "50"
    second.applicability["rrr"] = "500"
    second.value.values = ["401"]
    normalize(second, values=("401",), unit="W/(m*K)")
    document = MaterialDocument(
        material=COPPER,
        properties=[first, second],
        correlations=[_correlation()],
        generator=Generator(version="0.1.0"),
    )
    check_document(document, UNIT_PROPERTY_TABLE)
    assert "conflicting_values" not in codes(document)
