"""差分駆動バッチ（docs/14 の B-0 / B-1）。ネットワークは使わない。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from matkit.agent.batch import (
    build_plan,
    digest_markdown,
    execute_plan,
    list_batches,
    save_batch,
)
from matkit.config import Settings
from matkit.demo import build
from matkit.models import License, RawRecord, utc_now
from matkit.store import sha256_bytes

from .conftest import load_nist_copper

PROFILE_304 = {
    "schema_version": "0.1.0-draft",
    "profile_id": "stainless-304-study",
    "revision": 1,
    "material": {"key": "stainless-304"},
    "requirements": [
        {
            "property": "youngs_modulus",
            "temperature": {"kind": "point", "value": "300", "unit": "K"},
            "allowed_value_basis": ["measured"],
        }
    ],
}


def _store_tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(root)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.fixture()
def demo_store(tmp_path: Path) -> Settings:
    root = tmp_path / "demo"
    build(root, verbose=False)
    return Settings(store_root=root, offline=True)


@pytest.fixture()
def raw_store(tmp_path: Path) -> Settings:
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
    settings.store.save_profile(
        {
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
    )
    return settings


# --- plan ---


def test_plan_does_not_touch_the_store(demo_store: Settings) -> None:
    before = _store_tree_hash(demo_store.store_root)
    plan = build_plan(demo_store)
    assert plan.targets
    assert _store_tree_hash(demo_store.store_root) == before


def test_plan_reports_differences_without_faking_coverage(demo_store: Settings) -> None:
    plan = build_plan(demo_store)
    targets = {target.profile_id: target for target in plan.targets}

    copper = targets["copper-study"]
    assert copper.status == "no_needs"
    assert copper.needs == []
    assert copper.note and "一致しない文書" in copper.note

    stainless = targets["stainless-304-study"]
    assert stainless.status == "handoff"
    kinds = {need.kind for need in stainless.needs}
    assert "missing_value" in kinds
    # 区分多項式は評価しない（係数の保存のみ）
    assert any(
        need.kind == "unevaluated" and "評価できる形ではない" in need.detail
        for need in stainless.needs
    )
    assert all(action.tool == "handoff" for action in stainless.actions)


def test_plan_proposes_extract_when_a_raw_has_no_document(raw_store: Settings) -> None:
    plan = build_plan(raw_store)
    target = plan.targets[0]
    assert target.status == "needs_actions"
    assert [action.tool for action in target.actions] == ["extract"]
    assert target.actions[0].targets


def test_plan_uses_handoff_when_network_is_denied(tmp_path: Path) -> None:
    settings = Settings(store_root=tmp_path / "linkonly", offline=True)
    settings.store.ensure()
    settings.store.save_profile(
        {
            "schema_version": "0.1.0-draft",
            "profile_id": "copper-link",
            "revision": 1,
            "material": {"key": "copper"},
            "requirements": [{"property": "density", "allowed_value_basis": ["measured"]}],
        }
    )
    plan = build_plan(settings, network="deny")
    actions = [action.tool for action in plan.targets[0].actions]
    assert "fetch" not in actions
    assert "handoff" in actions

    plan = build_plan(settings, network="adopted-only")
    assert "fetch" in [action.tool for action in plan.targets[0].actions]

    # 物性で絞り込める
    narrowed = build_plan(settings, properties=["youngs_modulus"])
    assert all(need.property in {None, "youngs_modulus"} for need in narrowed.targets[0].needs)


def test_plan_basis_mismatch_is_separate_from_missing(raw_store: Settings) -> None:
    """実測のみを要求したとき、計算値しか無ければ `basis_mismatch` として区別する。"""
    raw_store.store.save_profile(
        {
            "schema_version": "0.1.0-draft",
            "profile_id": "measured-only",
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
    )
    plan = build_plan(raw_store, profile_ids=["measured-only"])
    execute_plan(raw_store, plan)  # 抽出 → 評価（計算値になる）

    after = build_plan(raw_store, profile_ids=["measured-only"])
    kinds = {need.kind for need in after.targets[0].needs}
    assert "basis_mismatch" in kinds
    assert after.targets[0].status == "handoff"


# --- run ---


def test_run_fills_local_needs_and_converges(raw_store: Settings) -> None:
    plan = build_plan(raw_store)
    result = execute_plan(raw_store, plan)

    assert result.status == "succeeded"
    entry = result.runs[0]
    assert entry["status"] == "succeeded"
    assert entry["actions"] >= 2  # 抽出 + 評価（+ 正規化 + 検査）
    report = json.loads(Path(entry["report"]).read_text())
    assert report["batch_id"] == plan.batch_id
    assert report["needs"]

    # 1 回で足りない差分（抽出後に評価）も同じ Run で埋まる
    after = build_plan(raw_store)
    assert after.targets[0].needs == []
    assert after.targets[0].status == "no_needs"

    # 2 回目は何も実行しない
    second = execute_plan(raw_store, after)
    assert second.runs[0]["status"] == "skipped"
    assert second.runs[0]["actions"] == 0


def test_run_skips_targets_with_only_handoff(demo_store: Settings) -> None:
    plan = build_plan(demo_store)
    result = execute_plan(demo_store, plan)
    statuses = {run["profile_id"]: run["status"] for run in result.runs}
    assert statuses == {"copper-study": "skipped", "stainless-304-study": "skipped"}


def test_run_can_wait_for_human_approval(raw_store: Settings) -> None:
    plan = build_plan(raw_store)
    result = execute_plan(raw_store, plan, report_approval="human")
    assert result.runs[0]["status"] == "awaiting_human"


def test_run_records_denied_fetch_without_network(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(store_root=tmp_path / "fetchdeny", offline=True)
    settings.store.ensure()
    settings.store.save_profile(
        {
            "schema_version": "0.1.0-draft",
            "profile_id": "copper-link",
            "revision": 1,
            "material": {"key": "copper"},
            "requirements": [{"property": "density", "allowed_value_basis": ["measured"]}],
        }
    )

    def boom(*args, **kwargs):
        raise AssertionError("fetch must not run in a batch")

    monkeypatch.setattr("matkit.agent.tools.get_source", boom)
    plan = build_plan(settings, network="adopted-only", budget_fetches=1)
    assert "fetch" in [action.tool for action in plan.targets[0].actions]

    # plan の network を deny にした実行では取得しない
    plan = plan.model_copy(update={"network": "deny"})
    result = execute_plan(settings, plan)
    assert result.runs[0]["status"] in {"succeeded", "awaiting_human", "failed"}


# --- 保存と表示 ---


def test_batch_files_and_digest(raw_store: Settings) -> None:
    plan = build_plan(raw_store)
    result = execute_plan(raw_store, plan)
    path = save_batch(raw_store, plan, result)

    assert path.name == "batch.json"
    directory = path.parent
    assert (directory / "plan.json").exists()
    assert (directory / "digest.md").exists()

    payload = json.loads(path.read_text())
    assert payload["batch_id"] == plan.batch_id
    assert payload["result"]["runs"][0]["status"] == "succeeded"

    digest = digest_markdown(plan, result)
    assert "## 実行結果" in digest
    assert "条件の一致は未確認" in digest_markdown(build_plan(raw_store))
    assert [item["batch_id"] for item in list_batches(raw_store)] == [plan.batch_id]


# --- CLI ---


def _cli():
    from typer.testing import CliRunner

    from matkit.cli import app

    return CliRunner(), app


def test_cli_batch_plan_and_run(raw_store: Settings) -> None:
    from matkit.errors import EXIT_OK

    runner, app = _cli()
    store = str(raw_store.store_root)

    planned = runner.invoke(
        app, ["batch", "plan", "--store", store, "--json"], catch_exceptions=False
    )
    assert planned.exit_code == EXIT_OK
    payload = json.loads(planned.stdout)["data"]
    assert payload["summary"]["needs_actions"] == 1
    assert payload["plan"]["targets"][0]["actions"][0]["tool"] == "extract"

    started = runner.invoke(
        app, ["batch", "run", "--store", store, "--json"], catch_exceptions=False
    )
    assert started.exit_code == EXIT_OK
    data = json.loads(started.stdout)["data"]
    batch_id = data["batch"]["batch_id"]
    assert data["batch"]["runs"][0]["status"] in {"succeeded", "awaiting_human"}

    listed = runner.invoke(
        app, ["batch", "list", "--store", store, "--json"], catch_exceptions=False
    )
    assert [item["batch_id"] for item in json.loads(listed.stdout)["data"]["batches"]] == [batch_id]

    status = runner.invoke(
        app, ["batch", "status", batch_id, "--store", store, "--json"], catch_exceptions=False
    )
    assert status.exit_code == EXIT_OK
    assert json.loads(status.stdout)["data"]["batch_id"] == batch_id

    digest = runner.invoke(
        app, ["batch", "digest", batch_id, "--store", store], catch_exceptions=False
    )
    assert "実行結果" in digest.stdout


def test_cli_batch_unknown_profile_is_data_error(raw_store: Settings) -> None:
    from matkit.errors import EXIT_DATA

    runner, app = _cli()
    result = runner.invoke(
        app,
        ["batch", "plan", "--profile", "nope", "--store", str(raw_store.store_root), "--json"],
        catch_exceptions=False,
    )
    assert result.exit_code == EXIT_DATA
    assert json.loads(result.stdout)["ok"] is False
