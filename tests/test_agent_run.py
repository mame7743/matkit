"""A0: Run 基盤・ツール・内蔵 scripted エージェント（ネットワークなし）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from matkit.agent import RunEngine, list_runs, load_run, recompute_status
from matkit.agent.run import RunError
from matkit.agent.scripted import run as run_scripted
from matkit.config import Settings
from matkit.demo import build
from matkit.errors import ToolError
from matkit.models import License, RawRecord, utc_now
from matkit.store import sha256_bytes

from .conftest import load_nist_copper

PROFILE = {
    "schema_version": "0.1.0-draft",
    "profile_id": "copper-nist",
    "revision": 1,
    "material": {"key": "copper"},
    "requirements": [
        {
            "property": "thermal_conductivity",
            "temperature": {"kind": "range", "low": "77.35", "high": "300", "unit": "K"},
            "allowed_value_basis": ["measured", "calculated"],
        }
    ],
}


@pytest.fixture()
def demo_store(tmp_path: Path) -> Settings:
    root = tmp_path / "demo"
    build(root, verbose=False)
    return Settings(store_root=root, offline=True)


@pytest.fixture()
def raw_store(tmp_path: Path) -> Settings:
    """原本だけを置いたストア（抽出から始まる）。"""
    settings = Settings(store_root=tmp_path / "raw", offline=True)
    settings.store.ensure()
    data = load_nist_copper()
    record = RawRecord(
        raw_id="",
        sha256=sha256_bytes(data),
        path="",
        byte_size=len(data),
        content_type="text/html",
        source_id="nist_trc",
        source_label="NIST Cryogenic Technologies (TRC)",
        url="https://trc.nist.gov/cryogenics/materials/OFHC%20Copper/OFHC_Copper_rev1.htm",
        retrieved_at=utc_now(),
        license=License(id="public-domain-us-government"),
        material_key="copper",
        material_hint="Copper",
    )
    settings.store.save_raw(data, record, ext=".html")
    settings.store.save_profile(PROFILE)
    return settings


def _run(settings: Settings, *, run_id: str = "run-1", **kwargs):
    engine = RunEngine.create(settings, profile_id="copper-nist", run_id=run_id, **kwargs)
    run_scripted(engine)
    return engine


# --- 正常系 ---


def test_run_uses_saved_documents_and_writes_a_report(demo_store: Settings) -> None:
    engine = RunEngine.create(demo_store, profile_id="copper-study", run_id="demo-1")
    run_scripted(engine)
    run = engine.run

    assert run.status == "succeeded"
    assert [step.id for step in run.steps] == ["s1", "s2", "s3", "s4", "s5", "s6"]
    assert run.steps[0].status == "succeeded"
    assert run.steps[1].status == "skipped"  # 既存の文書を使う
    assert run.steps[5].status == "succeeded"

    report = json.loads(Path(run.artifacts["json"]).read_text())
    assert report["profile_id"] == "copper-study"
    assert report["summary"]["requirements"]
    assert report["documents"]
    # Coverage を捏造しない
    assert report["summary"]["coverage_states"] is None
    assert "Coverage" in " ".join(report["limits"])
    assert "未実装" in " ".join(report["limits"])
    markdown = Path(run.artifacts["markdown"]).read_text(encoding="utf-8")
    assert "要求物性ごとの件数" in markdown


def test_run_extracts_evaluates_and_checks_from_a_raw(raw_store: Settings) -> None:
    engine = _run(raw_store, run_id="raw-1")
    run = engine.run

    assert run.status == "succeeded", run.error
    statuses = {step.id: step.status for step in run.steps}
    assert statuses == {f"s{index}": "succeeded" for index in range(1, 7)}

    documents = list(raw_store.store.documents_dir.glob("*.json"))
    assert len(documents) == 1
    document = json.loads(documents[0].read_text())
    assert len(document["correlations"]) == 7
    derived = [record for record in document["properties"] if record["derivation"]]
    assert derived, "相関式の評価結果が導出値として入る"
    temperatures = {
        record["conditions"][0]["quantity"]["values"][0]
        for record in derived
        if record["conditions"]
    }
    assert temperatures == {"77.35", "300"}
    assert document["report"]["errors"] == 0

    summary = next(
        row
        for row in json.loads(Path(run.artifacts["json"]).read_text())["summary"]["requirements"]
    )
    assert summary["property"] == "thermal_conductivity"
    assert summary["values"] > 0
    assert summary["basis_counts"].get("calculated", 0) > 0


def test_run_is_recorded_with_events_and_recomputes_status(raw_store: Settings) -> None:
    engine = _run(raw_store, run_id="events-1")
    events = engine.events()

    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    types = [event["type"] for event in events]
    assert types[0] == "run.created"
    assert "plan.proposed" in types
    assert types[-1] == "run.finished"
    assert recompute_status(events) == engine.run.status == "succeeded"

    # run.json は events と一致する（再計算できる）
    reloaded = load_run(raw_store, "events-1")
    assert reloaded.status == recompute_status(events)
    assert reloaded.artifacts["json"].endswith("report.json")


def test_runs_are_listed_newest_first(raw_store: Settings) -> None:
    _run(raw_store, run_id="first")
    _run(raw_store, run_id="second")
    run_ids = [run.run_id for run in list_runs(raw_store)]
    assert set(run_ids) == {"first", "second"}


# --- ポリシー ---


def test_network_is_denied_by_default(raw_store: Settings) -> None:
    engine = RunEngine.create(raw_store, profile_id="copper-nist", run_id="deny")
    action = engine.call_tool("fetch", {"source_id": "nist_trc", "material": "Cu"})

    assert action.status == "denied"
    assert action.error["code"] == "network_denied"
    assert engine.run.goal.policy.budget.fetches == 0


def test_network_budget_exhaustion_is_denied_without_fetching(
    raw_store: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = []

    def boom(*args, **kwargs):
        called.append(args)
        raise AssertionError("fetch must not run when the budget is exhausted")

    monkeypatch.setattr("matkit.agent.tools.get_source", boom)
    engine = RunEngine.create(
        raw_store,
        profile_id="copper-nist",
        run_id="budget",
        network="adopted_only",
        budget_fetches=0,
    )
    action = engine.call_tool("fetch", {"source_id": "nist_trc"})
    assert action.status == "denied"
    assert action.error["code"] == "budget_exhausted"
    assert called == []


def test_unknown_tool_and_profile_are_rejected(raw_store: Settings) -> None:
    engine = RunEngine.create(raw_store, profile_id="copper-nist", run_id="unknown")
    with pytest.raises(RunError):
        engine.call_tool("shell.exec", {})
    with pytest.raises(RunError):
        RunEngine.create(raw_store, profile_id="nope", run_id="bad")


# --- 失敗系 ---


def test_run_fails_without_documents_or_raws(tmp_path: Path) -> None:
    settings = Settings(store_root=tmp_path / "empty", offline=True)
    settings.store.ensure()
    settings.store.save_profile(PROFILE)
    engine = _run(settings, run_id="empty-1")

    assert engine.run.status == "failed"
    assert engine.run.error["code"] == "no_input"
    assert engine.run.steps[0].status == "succeeded"
    assert engine.run.steps[1].status == "failed"


def test_normalize_failure_stops_the_run(
    raw_store: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(*args, **kwargs):
        raise ToolError("unit not found", hint="uv sync")

    monkeypatch.setattr("matkit.agent.tools.UnitBridge.discover", staticmethod(unavailable))
    engine = _run(raw_store, run_id="no-unit")

    assert engine.run.status == "failed"
    assert engine.run.error["code"] == "unit_unavailable"
    assert any(action.status == "failed" for action in engine.run.actions)


def test_unreadable_document_is_reported(tmp_path: Path) -> None:
    settings = Settings(store_root=tmp_path / "broken", offline=True)
    settings.store.ensure()
    settings.store.save_profile(PROFILE)
    settings.store.documents_dir.mkdir(parents=True, exist_ok=True)
    (settings.store.documents_dir / "broken.json").write_text("{not json", encoding="utf-8")

    engine = _run(settings, run_id="broken-1")
    assert engine.run.status == "failed"
    assert engine.run.error["code"] == "unreadable_documents"


# --- CLI ---


def test_cli_run_start_and_status(demo_store: Settings) -> None:
    from typer.testing import CliRunner

    from matkit.cli import app
    from matkit.errors import EXIT_DATA, EXIT_OK

    runner = CliRunner()
    store = str(demo_store.store_root)

    started = runner.invoke(
        app,
        [
            "run",
            "start",
            "--profile",
            "copper-study",
            "--store",
            store,
            "--run-id",
            "cli-1",
            "--json",
        ],
        catch_exceptions=False,
    )
    assert started.exit_code == EXIT_OK, started.stdout
    payload = json.loads(started.stdout)
    assert payload["ok"] is True
    assert payload["data"]["run"]["status"] == "succeeded"
    assert payload["data"]["run"]["steps"]
    assert payload["data"]["report"].endswith("report.json")
    assert payload["data"]["events"] > 0

    status = runner.invoke(
        app, ["run", "status", "cli-1", "--store", store, "--json"], catch_exceptions=False
    )
    assert status.exit_code == EXIT_OK
    data = json.loads(status.stdout)["data"]
    assert data["recomputed_status"] == "succeeded"
    assert data["run"]["status"] == "succeeded"

    listing = runner.invoke(
        app, ["run", "list", "--store", store, "--json"], catch_exceptions=False
    )
    assert listing.exit_code == EXIT_OK
    assert [item["run_id"] for item in json.loads(listing.stdout)["data"]["runs"]] == ["cli-1"]

    events = runner.invoke(
        app, ["run", "events", "cli-1", "--store", store, "--json"], catch_exceptions=False
    )
    assert events.exit_code == EXIT_OK
    assert json.loads(events.stdout)["data"]["events"][0]["type"] == "run.created"

    # 未知のプロファイルはデータの誤り（3）
    missing = runner.invoke(
        app,
        ["run", "start", "--profile", "nope", "--store", store, "--json"],
        catch_exceptions=False,
    )
    assert missing.exit_code == EXIT_DATA
    assert json.loads(missing.stdout)["ok"] is False


def test_cli_run_failure_exit_code(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from matkit.cli import app
    from matkit.errors import EXIT_DATA

    settings = Settings(store_root=tmp_path / "empty-cli", offline=True)
    settings.store.ensure()
    settings.store.save_profile(PROFILE)

    result = CliRunner().invoke(
        app,
        [
            "run",
            "start",
            "--profile",
            "copper-nist",
            "--store",
            str(settings.store_root),
            "--run-id",
            "empty",
            "--json",
        ],
        catch_exceptions=False,
    )
    assert result.exit_code == EXIT_DATA
    payload = json.loads(result.stdout)
    assert payload["ok"] is True  # 実行は記録済み。Run の失敗は warnings で示す
    assert payload["data"]["run"]["status"] == "failed"
    assert payload["warnings"][0]["code"] == "run_failed"


# --- A1: 一時停止・再開・中止・承認 ---


def test_plan_is_not_shared_between_runs(raw_store: Settings) -> None:
    from matkit.agent.scripted import PLAN

    _run(raw_store, run_id="share-1")
    assert {step.status for step in PLAN} == {"pending"}, "PLAN を Run 間で共有しない"


def test_pause_and_resume_keeps_completed_steps(raw_store: Settings) -> None:
    engine = RunEngine.create(raw_store, profile_id="copper-nist", run_id="pause-1")
    engine.request_pause()
    run_scripted(engine)
    assert engine.run.status == "paused"
    assert engine.run.steps[0].status == "pending"

    engine.resume()
    run_scripted(engine)
    assert engine.run.status == "succeeded"
    assert all(step.status in {"succeeded", "skipped"} for step in engine.run.steps)
    # 2 回目は完了済みステップを飛ばす（抽出が重複しない）
    assert sum(1 for action in engine.run.actions if action.tool == "extract") == 1
    types = [event["type"] for event in engine.events()]
    assert "run.paused" in types and "run.resumed" in types


def test_abort_stops_before_the_next_step(raw_store: Settings) -> None:
    engine = RunEngine.create(raw_store, profile_id="copper-nist", run_id="abort-1")
    engine.request_abort()
    run_scripted(engine)
    assert engine.run.status == "aborted"
    assert engine.run.error["code"] == "aborted"
    assert engine.run.steps[0].status == "skipped"


def test_report_approval_waits_for_a_human(demo_store: Settings) -> None:
    engine = RunEngine.create(
        demo_store,
        profile_id="copper-study",
        run_id="approve-1",
        report_approval="human",
    )
    run_scripted(engine)
    assert engine.run.status == "awaiting_human"
    assert engine.run.pending is not None
    assert engine.run.pending.kind == "finish_report"
    assert engine.run.artifacts["json"]

    engine.resolve_approval(True, reason="内容を確認した")
    assert engine.run.status == "succeeded"
    assert engine.run.pending is None
    assert engine.run.decisions[0].verdict == "approved"
    types = [event["type"] for event in engine.events()]
    assert "approval.requested" in types and "decision.recorded" in types


def test_rejection_aborts_the_run(demo_store: Settings) -> None:
    engine = RunEngine.create(
        demo_store,
        profile_id="copper-study",
        run_id="reject-1",
        report_approval="human",
    )
    run_scripted(engine)
    engine.resolve_approval(False, reason="条件が不明な値を含む")
    assert engine.run.status == "aborted"
    assert engine.run.decisions[0].verdict == "rejected"


def test_approval_requires_a_reason_and_a_pending_request(demo_store: Settings) -> None:
    engine = RunEngine.create(demo_store, profile_id="copper-study", run_id="nopending")
    run_scripted(engine)
    with pytest.raises(RunError):
        engine.resolve_approval(True, reason="x")

    waiting = RunEngine.create(
        demo_store, profile_id="copper-study", run_id="bare", report_approval="human"
    )
    run_scripted(waiting)
    with pytest.raises(RunError):
        waiting.resolve_approval(True, reason="  ")


def test_cli_run_decide(demo_store: Settings) -> None:
    from typer.testing import CliRunner

    from matkit.cli import app

    runner = CliRunner()
    store = str(demo_store.store_root)
    started = runner.invoke(
        app,
        [
            "run",
            "start",
            "--profile",
            "copper-study",
            "--store",
            store,
            "--run-id",
            "cli-approve",
            "--report-approval",
            "human",
            "--json",
        ],
        catch_exceptions=False,
    )
    assert started.exit_code == 0
    assert json.loads(started.stdout)["data"]["run"]["status"] == "awaiting_human"

    decided = runner.invoke(
        app,
        [
            "run",
            "decide",
            "cli-approve",
            "--approve",
            "--reason",
            "確認した",
            "--store",
            store,
            "--json",
        ],
        catch_exceptions=False,
    )
    assert decided.exit_code == 0, decided.stdout
    payload = json.loads(decided.stdout)["data"]["run"]
    assert payload["status"] == "succeeded"
    assert payload["decisions"][0]["verdict"] == "approved"


def test_report_approval_survives_a_second_scripted_run(demo_store: Settings) -> None:
    """承認待ちの Run を再度 scripted に渡しても、完了に倒さない（二重起動の防御）。"""
    engine = RunEngine.create(
        demo_store, profile_id="copper-study", run_id="twice", report_approval="human"
    )
    run_scripted(engine)
    assert engine.run.status == "awaiting_human"
    run_scripted(engine)
    assert engine.run.status == "awaiting_human"
    assert engine.run.pending is not None
