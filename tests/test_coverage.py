"""Coverage（要求に対する充足判定・docs/09）のテスト。ネットワークは使わない。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from matkit.cli import app
from matkit.config import Settings
from matkit.coverage import build_coverage
from matkit.demo import build as build_demo
from matkit.documents import save_document
from matkit.errors import EXIT_OK, EXIT_USAGE, DataError
from matkit.models import (
    Condition,
    Derivation,
    Generator,
    License,
    Locator,
    MaterialDocument,
    MaterialInfo,
    PropertyRecord,
    Provenance,
    Quantity,
    RawReference,
    utc_now,
)
from matkit.workspace import Workspace

runner = CliRunner()


def _record(
    *,
    property_key: str = "thermal_conductivity",
    values: list[str] | None = None,
    unit: str = "W/(m*K)",
    temperature: tuple[str, str] | None = None,
    derived: bool = False,
    applicability: dict[str, str] | None = None,
) -> PropertyRecord:
    conditions = []
    if temperature is not None:
        value, unit_text = temperature
        conditions.append(
            Condition(
                name="temperature",
                quantity=Quantity(values=[value], unit=unit_text, unit_raw=unit_text),
                text=f"T = {value} {unit_text}",
            )
        )
    return PropertyRecord(
        id=f"rec-{property_key}-{values}-{temperature}",
        property=property_key,
        name_raw="thermal conductivity",
        value=Quantity(qualifier="exact", values=values or ["400"], unit=unit, unit_raw=unit),
        raw_text="x",
        conditions=conditions,
        applicability=applicability or {},
        derivation=(
            Derivation(
                correlation_id="corr-1",
                form="log10_polynomial",
                temperature_k=temperature[0] if temperature else "300",
            )
            if derived
            else None
        ),
        provenance=Provenance(
            raw_id="raw-0000000000000000",
            raw_sha256="0" * 64,
            source_id="nist_trc",
            url="https://example.invalid/copper",
            retrieved_at=utc_now(),
            license=License(id="public-domain-us-government"),
            extractor="test/0.0.0",
            locator=Locator(kind="html-table-cell", detail={"row": 1}),
        ),
    )


def _document(material: MaterialInfo, records: list[PropertyRecord]) -> MaterialDocument:
    return MaterialDocument(
        material=material,
        properties=records,
        generator=Generator(version="test"),
        raws=[
            RawReference(
                raw_id="raw-0000000000000000",
                source_id="nist_trc",
                url="https://example.invalid/copper",
                retrieved_at=utc_now(),
                sha256="0" * 64,
                license=License(id="public-domain-us-government"),
            )
        ],
    )


def _store(tmp_path: Path, *, documents=None, profiles=None) -> Settings:
    settings = Settings(store_root=tmp_path / "store", offline=True)
    settings.store.ensure()
    for index, document in enumerate(documents or []):
        save_document(document, settings.store.documents_dir / f"doc-{index}.json")
    for profile in profiles or []:
        settings.store.save_profile(profile)
    return settings


def _workspace(settings: Settings) -> Workspace:
    return Workspace(settings=settings, documents_paths=[])


def _profile(**overrides) -> dict:
    payload = {
        "schema_version": "0.1.0-draft",
        "profile_id": "copper-study",
        "revision": 1,
        "material": {"key": "copper"},
        "requirements": [
            {
                "property": "thermal_conductivity",
                "temperature": {"kind": "point", "value": "300", "unit": "K"},
                "allowed_value_basis": ["measured"],
            }
        ],
    }
    payload.update(overrides)
    return payload


def test_missing_when_no_matching_document(tmp_path: Path) -> None:
    settings = _store(
        tmp_path, documents=[_document(MaterialInfo(name="Copper", key="copper"), [])]
    )
    report = build_coverage(_workspace(settings), _profile())
    item = report.items[0]
    assert item.state == "missing"
    assert {reason.code for reason in item.reasons} >= {"missing_value", "scope"}
    assert item.counts["total"] == 0


def test_material_mismatch_is_excluded_not_counted(tmp_path: Path) -> None:
    settings = _store(
        tmp_path,
        documents=[
            _document(
                MaterialInfo(name="304 Stainless", key="stainless-304"),
                [_record(temperature=("300", "K"))],
            )
        ],
    )
    report = build_coverage(_workspace(settings), _profile())
    assert report.items[0].state == "missing"
    assert report.excluded_documents[0]["reason"] == "material_mismatch"


def test_matching_value_stops_at_acquired_unverified(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [_record(temperature=("300", "K"))],
    )
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), _profile())
    item = report.items[0]
    assert item.state == "acquired_unverified"
    codes = {reason.code for reason in item.reasons}
    # 原本照合の記録が無いので verified にはしない。
    assert "source_not_verified" in codes
    assert item.candidates[0].fit == "match"


def test_temperature_is_compared_after_exact_conversion(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [_record(temperature=("293.15", "K"))],
    )
    settings = _store(tmp_path, documents=[document])
    profile = _profile(
        requirements=[
            {
                "property": "thermal_conductivity",
                "temperature": {"kind": "point", "value": "20", "unit": "°C"},
                "allowed_value_basis": ["measured"],
            }
        ]
    )
    report = build_coverage(_workspace(settings), profile)
    assert report.items[0].candidates[0].axes["temperature"] == "match"
    assert report.items[0].state == "acquired_unverified"


def test_temperature_mismatch_keeps_the_value_as_candidate(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [_record(temperature=("77.35", "K"))],
    )
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), _profile())
    item = report.items[0]
    assert item.state == "candidate"
    assert "temperature_mismatch" in {reason.code for reason in item.reasons}


def test_value_without_temperature_cannot_satisfy_a_temperature_requirement(
    tmp_path: Path,
) -> None:
    document = _document(MaterialInfo(name="Copper", key="copper"), [_record()])
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), _profile())
    item = report.items[0]
    assert item.state == "candidate"
    assert "condition_unknown" in {reason.code for reason in item.reasons}


def test_grade_unknown_is_not_treated_as_matching(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [_record(temperature=("300", "K"))],
    )
    profile = _profile(material={"key": "copper", "grade": "C10100"})
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), profile)
    item = report.items[0]
    assert item.candidates[0].axes["grade"] == "unknown"
    assert item.state == "candidate"
    assert "grade_unknown" in {reason.code for reason in item.reasons}


def test_disallowed_value_basis_is_a_mismatch(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [_record(temperature=("300", "K"), derived=True)],
    )
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), _profile())
    item = report.items[0]
    assert item.candidates[0].value_basis == "calculated"
    assert item.candidates[0].axes["value_basis"] == "mismatch"
    assert item.state == "candidate"
    assert "basis_mismatch" in {reason.code for reason in item.reasons}


def test_required_condition_must_match_the_value_side(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [
            _record(temperature=("300", "K"), derived=True, applicability={"rrr": "50"}),
            _record(
                temperature=("300", "K"),
                values=["397.6"],
                derived=True,
                applicability={"rrr": "100"},
            ),
        ],
    )
    profile = _profile(
        requirements=[
            {
                "property": "thermal_conductivity",
                "temperature": {"kind": "point", "value": "300", "unit": "K"},
                "allowed_value_basis": ["measured", "calculated"],
                "conditions": {"rrr": "100"},
            }
        ]
    )
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), profile)
    item = report.items[0]
    fits = sorted(candidate.fit for candidate in item.candidates)
    assert fits == ["match", "mismatch"]
    assert item.state == "acquired_unverified"
    codes = {reason.code for reason in item.reasons}
    assert "condition_unrequested" not in codes


def test_unrequested_condition_is_reported_but_not_used_to_filter(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [_record(temperature=("300", "K"), derived=True, applicability={"rrr": "500"})],
    )
    profile = _profile(
        requirements=[
            {
                "property": "thermal_conductivity",
                "temperature": {"kind": "point", "value": "300", "unit": "K"},
                "allowed_value_basis": ["measured", "calculated"],
            }
        ]
    )
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), profile)
    item = report.items[0]
    assert item.candidates[0].unrequested_conditions == ["rrr=500"]
    assert item.state == "acquired_unverified"
    assert "condition_unrequested" in {reason.code for reason in item.reasons}


def test_range_requirement_is_not_satisfied_by_one_point(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [_record(temperature=("300", "K"))],
    )
    profile = _profile(
        requirements=[
            {
                "property": "thermal_conductivity",
                "temperature": {"kind": "range", "low": "77.35", "high": "300", "unit": "K"},
                "allowed_value_basis": ["measured"],
            }
        ]
    )
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), profile)
    item = report.items[0]
    codes = {reason.code for reason in item.reasons}
    assert "range_partially_covered" in codes
    assert "point_for_range" in {reason.code for reason in item.candidates[0].reasons}


def test_origin_of_measured_values_is_marked_unverified(tmp_path: Path) -> None:
    document = _document(
        MaterialInfo(name="Copper", key="copper"),
        [_record(temperature=("300", "K"))],
    )
    report = build_coverage(_workspace(_store(tmp_path, documents=[document])), _profile())
    candidate = report.items[0].candidates[0]
    assert candidate.value_basis == "measured"
    assert candidate.basis_evidence == "assumption"
    assert "basis_unverified" in {reason.code for reason in candidate.reasons}


def test_delta_unit_in_profile_is_a_data_error(tmp_path: Path) -> None:
    profile = _profile(
        requirements=[
            {
                "property": "thermal_conductivity",
                "temperature": {"kind": "point", "value": "10", "unit": "ΔK"},
                "allowed_value_basis": ["measured"],
            }
        ]
    )
    settings = _store(tmp_path)
    with pytest.raises(DataError) as excinfo:
        build_coverage(_workspace(settings), profile)
    assert "要求温度が不正" in excinfo.value.message


def test_invalid_profile_is_reported_as_data_error(tmp_path: Path) -> None:
    settings = _store(tmp_path)
    with pytest.raises(DataError):
        build_coverage(_workspace(settings), _profile(schema_version="9.9.9"))


def test_cli_coverage_reports_demo_store(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    build_demo(root, verbose=False)
    result = runner.invoke(app, ["coverage", "--store", str(root), "--json"])
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["command"] == "coverage"
    reports = payload["data"]["reports"]
    assert {report["profile_id"] for report in reports} == {
        "copper-study",
        "stainless-304-study",
    }
    for report in reports:
        assert report["summary"]["requirements"] == len(report["items"])
        for item in report["items"]:
            assert item["state"] in {
                "missing",
                "candidate",
                "acquired_unverified",
                "verified",
                "accepted",
            }


def test_cli_coverage_keeps_shortfalls_out_of_the_exit_code(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    build_demo(root, verbose=False)
    result = runner.invoke(app, ["coverage", "--store", str(root)])
    assert result.exit_code == EXIT_OK
    assert "Coverage: copper-study" in result.stdout
    assert "source_not_verified" in result.stdout or "grade_unknown" in result.stdout


def test_cli_coverage_rejects_unknown_profile(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    build_demo(root, verbose=False)
    result = runner.invoke(
        app, ["coverage", "--store", str(root), "--profile", "does-not-exist", "--json"]
    )
    assert result.exit_code == EXIT_USAGE
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
