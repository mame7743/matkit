"""観測 DB の検索（`matkit db`）と調査出力（`matkit export`）。ネットワークは使わない。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from matkit.cli import app
from matkit.config import Settings
from matkit.documents import save_document
from matkit.errors import EXIT_DATA, EXIT_OK, EXIT_USAGE, DataError, UsageError
from matkit.library import build_export, export_markdown, query_observations
from matkit.models import (
    Condition,
    Derivation,
    Generator,
    License,
    Locator,
    MaterialDocument,
    MaterialInfo,
    NormalizedValue,
    PropertyRecord,
    Provenance,
    Quantity,
    RawReference,
    ToolInfo,
    ValidationResult,
    utc_now,
)
from matkit.review import record_decision, record_verification

runner = CliRunner()

PROFILE = {
    "schema_version": "0.1.0-draft",
    "profile_id": "copper-study",
    "revision": 1,
    "material": {"key": "copper"},
    "requirements": [
        {
            "property": "thermal_conductivity",
            "temperature": {"kind": "point", "value": "300", "unit": "K"},
            "allowed_value_basis": ["measured", "calculated"],
            "conditions": {"rrr": "50"},
        }
    ],
}
ADOPTED = "copper:thermal_conductivity:adopted"
RESTRICTED = "copper:thermal_conductivity:restricted"


def _record(
    record_id: str,
    *,
    values: list[str],
    license_id: str,
    redistribution: str,
    temperature: str = "300",
    rrr: str = "50",
) -> PropertyRecord:
    return PropertyRecord(
        id=record_id,
        property="thermal_conductivity",
        name_raw="thermal conductivity",
        value=Quantity(qualifier="exact", values=values, unit="W/(m*K)", unit_raw="W/(m*K)"),
        raw_text=f"{values[0]} W/(m*K)",
        conditions=[
            Condition(
                name="temperature",
                quantity=Quantity(values=[temperature], unit="K", unit_raw="K"),
                text=f"T = {temperature} K",
            )
        ],
        applicability={"rrr": rrr},
        derivation=(
            Derivation(
                correlation_id=f"corr-{record_id}",
                form="log10_polynomial",
                temperature_k=temperature,
            )
            if record_id == ADOPTED
            else None
        ),
        normalized=NormalizedValue(
            qualifier="exact",
            values=values,
            unit="W/(m*K)",
            target_unit="W/(m*K)",
            tool=ToolInfo(name="unit"),
        ),
        validation=ValidationResult(checked_at=utc_now(), issues=[]),
        provenance=Provenance(
            raw_id="raw-0000000000000000",
            raw_sha256="0" * 64,
            source_id="nist_trc" if record_id == ADOPTED else "file",
            url="https://example.invalid/copper",
            retrieved_at=utc_now(),
            license=License(id=license_id, redistribution=redistribution),  # type: ignore[arg-type]
            extractor="test/0.0.0",
            locator=Locator(kind="html-table-cell", detail={"row": 1}),
        ),
    )


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    settings = Settings(store_root=tmp_path / "store", offline=True)
    settings.store.ensure()
    document = MaterialDocument(
        material=MaterialInfo(name="Copper", key="copper"),
        properties=[
            _record(
                ADOPTED,
                values=["392.3682449"],
                license_id="public-domain-us-government",
                redistribution="allowed",
            ),
            _record(
                RESTRICTED,
                values=["398.0"],
                license_id="unknown",
                redistribution="unknown",
            ),
        ],
        generator=Generator(version="test"),
        raws=[
            RawReference(
                raw_id="raw-0000000000000000",
                source_id="nist_trc",
                sha256="0" * 64,
                retrieved_at=utc_now(),
            )
        ],
    )
    save_document(document, settings.store.documents_dir / "copper.json")
    settings.store.save_profile(PROFILE)

    record_verification(settings, record_id=ADOPTED, actor="A. Ito", outcome="matches")
    record_decision(
        settings,
        record_id=ADOPTED,
        profile_id="copper-study",
        decision="adopt",
        purpose="CAE 熱伝導",
        rights_basis="NIST public domain",
        reason="300K・RRR 50",
        actor="A. Ito",
    )
    return settings


# --- 検索 ---


def test_query_returns_all_observations_by_default(settings: Settings) -> None:
    result = query_observations(settings, property_key="thermal_conductivity")
    assert result.counts["matched"] == 2
    rows = {row.record_id: row for row in result.rows}
    assert rows[ADOPTED].source_verified is True
    assert rows[ADOPTED].adoption == "adopt"
    assert rows[RESTRICTED].adoption is None


def test_query_filters_by_state_adopted(settings: Settings) -> None:
    result = query_observations(settings, state="adopted", profile_id="copper-study")
    assert [row.record_id for row in result.rows] == [ADOPTED]


def test_query_filters_by_state_verified(settings: Settings) -> None:
    result = query_observations(settings, state="verified")
    assert [row.record_id for row in result.rows] == [ADOPTED]


def test_adopted_state_requires_a_profile(settings: Settings) -> None:
    with pytest.raises(UsageError):
        query_observations(settings, state="adopted")


def test_query_excludes_values_without_temperature(settings: Settings) -> None:
    result = query_observations(settings, temperature="300", temperature_unit="K")
    assert result.counts["matched"] == 2
    result = query_observations(settings, temperature="26.85", temperature_unit="°C")
    assert result.counts["matched"] == 2
    result = query_observations(settings, temperature="77.35", temperature_unit="K")
    assert result.counts["matched"] == 0
    assert result.counts["excluded_temperature"] == 2


def test_query_rejects_unknown_material_and_property(settings: Settings) -> None:
    assert query_observations(settings, material="stainless-304").counts["matched"] == 0
    assert query_observations(settings, property_key="density").counts["matched"] == 0


def test_query_rejects_invalid_temperature_unit(settings: Settings) -> None:
    with pytest.raises(UsageError):
        query_observations(settings, temperature="300", temperature_unit="ΔK")


def test_query_requires_existing_profile_for_adopted(settings: Settings) -> None:
    with pytest.raises(DataError):
        query_observations(settings, state="adopted", profile_id="nope")


# --- 出力 ---


def test_export_omits_values_whose_rights_are_unconfirmed(settings: Settings) -> None:
    report = build_export(settings, PROFILE)
    by_id = {entry.record_id: entry for entry in report.observations}
    adopted = by_id[ADOPTED]
    assert adopted.value_raw == "392.3682449 W/(m*K)"
    assert adopted.rights["value_included"] == "yes"
    restricted = by_id[RESTRICTED]
    assert restricted.value_raw is None
    assert restricted.normalized is None
    assert restricted.rights["value_included"] == "no"
    assert restricted.locator["kind"] == "html-table-cell"
    reasons = {item["reason"] for item in report.excluded}
    assert "rights_unconfirmed" in reasons


def test_export_keeps_provenance_and_decisions(settings: Settings) -> None:
    report = build_export(settings, PROFILE)
    entry = next(item for item in report.observations if item.record_id == ADOPTED)
    assert entry.verification is not None
    assert entry.verification["actor"] == "A. Ito"
    assert entry.adoption is not None
    assert entry.adoption["purpose"] == "CAE 熱伝導"
    assert entry.adoption["rights_basis"] == "NIST public domain"
    assert entry.temperature_k == "300"


def test_export_lists_shortfalls(settings: Settings) -> None:
    profile = json.loads(json.dumps(PROFILE))
    profile["requirements"].append(
        {
            "property": "youngs_modulus",
            "temperature": {"kind": "point", "value": "300", "unit": "K"},
            "allowed_value_basis": ["measured"],
        }
    )
    report = build_export(settings, profile)
    shortfalls = {item["property"]: item["state"] for item in report.shortfalls}
    assert shortfalls["youngs_modulus"] == "missing"


def test_export_markdown_matches_json_content(settings: Settings) -> None:
    report = build_export(settings, PROFILE)
    text = export_markdown(report)
    assert "# 調査結果: copper-study rev.1" in text
    assert "392.3682449" in text
    assert "（権利未確認のため値を出さない）" in text
    assert "human" in text
    assert "公開・再配布・商用利用の許可ではない" in text


# --- CLI ---


def _run(*args: str, store: Path) -> object:
    return runner.invoke(app, [*args, "--store", str(store)])


def test_cli_db_json(settings: Settings) -> None:
    result = _run("db", "--property", "thermal_conductivity", "--json", store=settings.store_root)
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert payload["command"] == "db"
    assert payload["data"]["counts"]["matched"] == 2
    assert {row["record_id"] for row in payload["data"]["rows"]} == {ADOPTED, RESTRICTED}


def test_cli_db_adopted_requires_profile(settings: Settings) -> None:
    result = _run("db", "--state", "adopted", "--json", store=settings.store_root)
    assert result.exit_code == EXIT_USAGE


def test_cli_export_writes_file(settings: Settings, tmp_path: Path) -> None:
    target = tmp_path / "out" / "report.json"
    result = _run(
        "export",
        "--profile",
        "copper-study",
        "--format",
        "json",
        "--out",
        str(target),
        "--json",
        store=settings.store_root,
    )
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert payload["data"]["observations"] == 2
    assert payload["data"]["excluded"] == 1
    artifact = json.loads(target.read_text())
    assert artifact["kind"] == "investigation_report"
    assert artifact["profile"]["profile_id"] == "copper-study"
    assert artifact["observations"][0]["rights"]["value_included"] in {"yes", "no"}


def test_cli_export_markdown_to_stdout(settings: Settings) -> None:
    result = _run("export", "--profile", "copper-study", store=settings.store_root)
    assert result.exit_code == EXIT_OK
    assert "# 調査結果: copper-study" in result.stdout


def test_cli_export_unknown_profile_is_data_error(settings: Settings) -> None:
    result = _run("export", "--profile", "nope", "--json", store=settings.store_root)
    assert result.exit_code == EXIT_DATA


def test_cli_export_rejects_unknown_format(settings: Settings) -> None:
    result = _run(
        "export",
        "--profile",
        "copper-study",
        "--format",
        "csv",
        "--json",
        store=settings.store_root,
    )
    assert result.exit_code != EXIT_OK
