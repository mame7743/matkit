"""原本照合・用途別採用の記録と、Coverage の verified / accepted（docs/09 §3）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from matkit.cli import app
from matkit.config import Settings
from matkit.coverage import build_coverage
from matkit.documents import save_document
from matkit.errors import EXIT_DATA, EXIT_OK, DataError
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
from matkit.review import (
    list_decisions,
    list_verifications,
    record_decision,
    record_fingerprint,
    record_verification,
)
from matkit.workspace import Workspace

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
            "allowed_value_basis": ["calculated"],
            "conditions": {"rrr": "50"},
        }
    ],
}
RECORD_ID = "copper:thermal_conductivity:corr1:T300"


def _record(*, values: list[str] | None = None) -> PropertyRecord:
    return PropertyRecord(
        id=RECORD_ID,
        property="thermal_conductivity",
        name_raw="thermal conductivity",
        value=Quantity(
            qualifier="exact",
            values=values or ["392.3682449"],
            unit="W/(m*K)",
            unit_raw="W/(m*K)",
        ),
        raw_text="392.3682449 W/(m*K)",
        conditions=[
            Condition(
                name="temperature",
                quantity=Quantity(values=["300"], unit="K", unit_raw="K"),
                text="T = 300 K",
            )
        ],
        applicability={"rrr": "50", "correlation_id": "copper:corr1"},
        derivation=Derivation(
            correlation_id="copper:corr1", form="log10_polynomial", temperature_k="300"
        ),
        normalized=NormalizedValue(
            qualifier="exact",
            values=values or ["392.3682449"],
            unit="W/(m*K)",
            target_unit="W/(m*K)",
            tool=ToolInfo(name="unit"),
        ),
        validation=ValidationResult(checked_at=utc_now(), issues=[]),
        provenance=Provenance(
            raw_id="raw-0000000000000000",
            raw_sha256="0" * 64,
            source_id="nist_trc",
            url="https://example.invalid/copper",
            retrieved_at=utc_now(),
            license=License(id="public-domain-us-government"),
            extractor="test/0.0.0",
            locator=Locator(kind="html-table-cell", detail={"row": 1, "column": 2}),
        ),
    )


def _document(records: list[PropertyRecord]) -> MaterialDocument:
    return MaterialDocument(
        material=MaterialInfo(name="Copper", key="copper"),
        properties=records,
        generator=Generator(version="test"),
        raws=[
            RawReference(
                raw_id="raw-0000000000000000",
                source_id="nist_trc",
                sha256="0" * 64,
                retrieved_at=utc_now(),
                license=License(id="public-domain-us-government"),
            )
        ],
    )


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    settings = Settings(store_root=tmp_path / "store", offline=True)
    settings.store.ensure()
    save_document(_document([_record()]), settings.store.documents_dir / "copper.json")
    settings.store.save_profile(PROFILE)
    return settings


def _coverage(settings: Settings, profile: dict | None = None):
    workspace = Workspace(settings=settings, documents_paths=[])
    return build_coverage(workspace, profile or PROFILE)


# --- 指紋 ---


def test_fingerprint_changes_when_the_value_changes() -> None:
    assert record_fingerprint(_record()) == record_fingerprint(_record())
    assert record_fingerprint(_record()) != record_fingerprint(_record(values=["392.4"]))


def test_fingerprint_changes_when_the_normalized_value_changes() -> None:
    record = _record()
    changed = _record()
    assert changed.normalized is not None
    changed.normalized.values = ["392.368245"]
    assert record_fingerprint(record) != record_fingerprint(changed)


# --- 記録 ---


def test_verification_and_decision_are_appended_without_touching_the_document(
    settings: Settings,
) -> None:
    before = (settings.store.documents_dir / "copper.json").read_bytes()
    record = _record()
    verification = record_verification(
        settings,
        record_id=RECORD_ID,
        actor="A. Ito",
        outcome="matches",
        record=record,
    )
    decision = record_decision(
        settings,
        record_id=RECORD_ID,
        profile_id="copper-study",
        decision="adopt",
        purpose="CAE 熱伝導",
        rights_basis="NIST public domain",
        reason="300K・RRR 50 の評価値",
        actor="A. Ito",
        record=record,
    )
    assert verification.verification_id.startswith("ver-")
    assert decision.decision_id.startswith("dec-")
    assert (settings.store.documents_dir / "copper.json").read_bytes() == before
    assert len(list_verifications(settings)) == 1
    assert len(list_decisions(settings)) == 1
    lines = (settings.store.reviews_dir / "verifications.jsonl").read_text().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["record_fingerprint"] == record_fingerprint(record)


def test_adoption_requires_source_verification(settings: Settings) -> None:
    with pytest.raises(DataError) as excinfo:
        record_decision(
            settings,
            record_id=RECORD_ID,
            profile_id="copper-study",
            decision="adopt",
            purpose="CAE 熱伝導",
            rights_basis="NIST public domain",
            reason="理由",
            actor="A. Ito",
        )
    assert "原本照合" in excinfo.value.message


def test_adoption_requires_purpose_and_rights(settings: Settings) -> None:
    record = _record()
    record_verification(
        settings, record_id=RECORD_ID, actor="A. Ito", outcome="matches", record=record
    )
    with pytest.raises(DataError):
        record_decision(
            settings,
            record_id=RECORD_ID,
            profile_id="copper-study",
            decision="adopt",
            rights_basis="NIST public domain",
            reason="理由",
            actor="A. Ito",
            record=record,
        )
    with pytest.raises(DataError):
        record_decision(
            settings,
            record_id=RECORD_ID,
            profile_id="copper-study",
            decision="adopt",
            purpose="CAE 熱伝導",
            reason="理由",
            actor="A. Ito",
            record=record,
        )


def test_unknown_profile_or_record_is_rejected(settings: Settings) -> None:
    with pytest.raises(DataError):
        record_decision(
            settings,
            record_id=RECORD_ID,
            profile_id="missing-profile",
            decision="hold",
            reason="理由",
            actor="A. Ito",
        )
    with pytest.raises(DataError):
        record_verification(settings, record_id="no-such-record", actor="A. Ito", outcome="matches")


# --- Coverage との連携 ---


def test_coverage_reaches_verified_only_with_a_verification_record(settings: Settings) -> None:
    item = _coverage(settings).items[0]
    assert item.state == "acquired_unverified"
    assert "source_not_verified" in {reason.code for reason in item.reasons}

    record_verification(settings, record_id=RECORD_ID, actor="A. Ito", outcome="matches")
    item = _coverage(settings).items[0]
    assert item.state == "verified"
    assert item.candidates[0].source_verified is True
    assert item.counts["source_verified"] == 1


def test_partially_matched_verification_does_not_verify(settings: Settings) -> None:
    record_verification(settings, record_id=RECORD_ID, actor="A. Ito", outcome="partially_matches")
    assert _coverage(settings).items[0].state == "acquired_unverified"


def test_check_errors_block_verification(settings: Settings) -> None:
    record = _record()
    record.validation = ValidationResult(
        checked_at=utc_now(),
        issues=[{"severity": "error", "code": "dimension_mismatch", "message": "x"}],  # type: ignore[list-item]
    )
    save_document(_document([record]), settings.store.documents_dir / "copper.json")
    record_verification(settings, record_id=RECORD_ID, actor="A. Ito", outcome="matches")
    item = _coverage(settings).items[0]
    assert item.state == "acquired_unverified"
    assert "check_errors" in {reason.code for reason in item.reasons}


def test_coverage_reaches_accepted_after_adoption(settings: Settings) -> None:
    record_verification(settings, record_id=RECORD_ID, actor="A. Ito", outcome="matches")
    record_decision(
        settings,
        record_id=RECORD_ID,
        profile_id="copper-study",
        decision="adopt",
        purpose="CAE 熱伝導",
        rights_basis="NIST public domain",
        reason="300K・RRR 50 の評価値",
        actor="A. Ito",
    )
    item = _coverage(settings).items[0]
    assert item.state == "accepted"
    candidate = item.candidates[0]
    assert candidate.adopted is True
    assert candidate.adoption_purpose == "CAE 熱伝導"
    assert candidate.rights_basis == "NIST public domain"
    assert "accepted" in {reason.code for reason in item.reasons}


def test_latest_decision_wins(settings: Settings) -> None:
    record_verification(settings, record_id=RECORD_ID, actor="A. Ito", outcome="matches")
    for decision in ("adopt", "reject"):
        record_decision(
            settings,
            record_id=RECORD_ID,
            profile_id="copper-study",
            decision=decision,  # type: ignore[arg-type]
            purpose="CAE 熱伝導",
            rights_basis="NIST public domain",
            reason=f"{decision} の理由",
            actor="A. Ito",
        )
    item = _coverage(settings).items[0]
    assert item.state == "verified"
    assert item.candidates[0].adoption == "reject"


def test_changed_value_invalidates_adoption(settings: Settings) -> None:
    record_verification(settings, record_id=RECORD_ID, actor="A. Ito", outcome="matches")
    record_decision(
        settings,
        record_id=RECORD_ID,
        profile_id="copper-study",
        decision="adopt",
        purpose="CAE 熱伝導",
        rights_basis="NIST public domain",
        reason="理由",
        actor="A. Ito",
    )
    save_document(
        _document([_record(values=["392.4"])]), settings.store.documents_dir / "copper.json"
    )
    item = _coverage(settings).items[0]
    assert item.state == "acquired_unverified"
    codes = {reason.code for reason in item.reasons}
    assert "review_stale" in codes
    assert item.candidates[0].review_stale is True


def test_changed_profile_revision_invalidates_adoption(settings: Settings) -> None:
    record_verification(settings, record_id=RECORD_ID, actor="A. Ito", outcome="matches")
    record_decision(
        settings,
        record_id=RECORD_ID,
        profile_id="copper-study",
        decision="adopt",
        purpose="CAE 熱伝導",
        rights_basis="NIST public domain",
        reason="理由",
        actor="A. Ito",
    )
    bumped = json.loads(json.dumps(PROFILE))
    bumped["revision"] = 2
    item = _coverage(settings, bumped).items[0]
    assert item.state == "verified"
    assert "review_stale" in {reason.code for reason in item.reasons}


# --- CLI ---


def _run(*args: str, store: Path) -> object:
    return runner.invoke(app, [*args, "--store", str(store)])


def test_cli_verify_and_decide(settings: Settings) -> None:
    result = _run(
        "review",
        "verify",
        RECORD_ID,
        "--actor",
        "A. Ito",
        "--outcome",
        "matches",
        "--json",
        store=settings.store_root,
    )
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert payload["data"]["verification"]["outcome"] == "matches"

    result = _run(
        "review",
        "decide",
        RECORD_ID,
        "--profile",
        "copper-study",
        "--decision",
        "adopt",
        "--purpose",
        "CAE 熱伝導",
        "--rights-basis",
        "NIST public domain",
        "--reason",
        "300K・RRR 50",
        "--actor",
        "A. Ito",
        "--json",
        store=settings.store_root,
    )
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert payload["data"]["decision"]["decision"] == "adopt"

    result = _run("review", "list", "--json", store=settings.store_root)
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert len(payload["data"]["verifications"]) == 1
    assert len(payload["data"]["decisions"]) == 1

    result = _run("coverage", "--json", store=settings.store_root)
    payload = json.loads(result.stdout)
    assert payload["data"]["reports"][0]["items"][0]["state"] == "accepted"


def test_cli_adopt_without_verification_exits_with_data_error(settings: Settings) -> None:
    result = _run(
        "review",
        "decide",
        RECORD_ID,
        "--profile",
        "copper-study",
        "--decision",
        "adopt",
        "--purpose",
        "CAE",
        "--rights-basis",
        "PD",
        "--reason",
        "理由",
        "--actor",
        "A. Ito",
        "--json",
        store=settings.store_root,
    )
    assert result.exit_code == EXIT_DATA
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert "原本照合" in payload["errors"][0]["message"]


def test_cli_rejects_unknown_decision_value(settings: Settings) -> None:
    result = _run(
        "review",
        "decide",
        RECORD_ID,
        "--profile",
        "copper-study",
        "--decision",
        "approve",
        "--reason",
        "理由",
        "--actor",
        "A. Ito",
        "--json",
        store=settings.store_root,
    )
    assert result.exit_code != EXIT_OK
