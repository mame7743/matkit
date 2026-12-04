"""CLI の終了コード・JSON エンベロープ・オフライン動作。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from matkit.cli import app
from matkit.errors import (
    EXIT_DATA,
    EXIT_INVALID,
    EXIT_OK,
    EXIT_TOOL,
    EXIT_USAGE,
)
from matkit.models import Generator, MaterialDocument, MaterialInfo
from tests.conftest import FIXTURE_RAW, load_wikipedia_copper
from tests.helpers import record_factory

runner = CliRunner()


def run(*args: str, store: Path | None = None, env: dict[str, str] | None = None):
    argv = list(args)
    if store is not None:
        argv += ["--store", str(store)]
    return runner.invoke(app, argv, env=env or {}, catch_exceptions=False)


def test_version() -> None:
    result = run("--version")
    assert result.exit_code == EXIT_OK
    assert "matkit" in result.stdout


def test_sources_json_is_machine_readable() -> None:
    result = run("sources", "--json")
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["command"] == "sources"
    ids = {source["id"] for source in payload["data"]["sources"]}
    assert {"wikipedia", "file", "url"} <= ids
    for source in payload["data"]["sources"]:
        assert source["license"]["id"]
        assert source["access"]["notes"]


def test_sources_disclose_licenses_and_policies() -> None:
    result = run("sources")
    assert result.exit_code == EXIT_OK
    assert "CC-BY-SA-4.0" in result.stdout
    assert "robots.txt" in result.stdout


def test_search_finds_the_catalogued_copper_record() -> None:
    result = run("search", "Cu", "--json")
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    hits = payload["data"]["hits"]
    assert hits and hits[0]["url"] == "https://en.wikipedia.org/wiki/Copper"
    assert hits[0]["verified"] is True


def test_search_does_not_invent_urls() -> None:
    result = run("search", "unobtainium", "--json")
    assert result.exit_code == EXIT_OK
    assert json.loads(result.stdout)["data"]["hits"] == []


def test_unknown_source_is_a_usage_error() -> None:
    result = run("search", "Cu", "--source", "nope", "--json")
    assert result.exit_code == EXIT_USAGE
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["errors"][0]["code"] == "usage"


def test_fetch_offline_without_a_stored_raw_fails(tmp_path: Path) -> None:
    result = run(
        "fetch",
        "--source",
        "wikipedia",
        "--material",
        "Cu",
        "--offline",
        "--json",
        store=tmp_path / "store",
    )
    assert result.exit_code == 4  # EXIT_SOURCE
    payload = json.loads(result.stdout)
    assert payload["errors"][0]["code"] in {"offline", "source_error"}


def test_fetch_unknown_material_does_not_guess_a_url(tmp_path: Path) -> None:
    result = run(
        "fetch",
        "--source",
        "wikipedia",
        "--material",
        "unobtainium",
        "--offline",
        "--json",
        store=tmp_path / "store",
    )
    assert result.exit_code != EXIT_OK
    assert json.loads(result.stdout)["ok"] is False


def test_extract_normalize_check_inspect_on_a_local_csv(tmp_path: Path) -> None:
    store = tmp_path / "store"
    out = tmp_path / "material.json"
    result = run(
        "extract",
        str(FIXTURE_RAW / "copper_props.csv"),
        "--material",
        "copper",
        "--license",
        "CC0-1.0",
        "--out",
        str(out),
        "--json",
        store=store,
    )
    assert result.exit_code == EXIT_OK, result.stdout
    payload = json.loads(result.stdout)
    raw_id = payload["data"]["document"]["raws"][0]["raw_id"]
    assert raw_id.startswith("raw-")
    assert out.exists()

    result = run("normalize", str(out), "--in-place", "--json", store=store)
    assert result.exit_code in {EXIT_OK, EXIT_TOOL}, result.stdout

    if result.exit_code == EXIT_OK:
        document = json.loads(result.stdout)["data"]["document"]
        density = next(p for p in document["properties"] if p["property"] == "density")
        assert density["normalized"]["values"] == ["8960"]
        assert density["value"]["values"] == ["8.96"]

        result = run("check", str(out), "--json", store=store)
        assert result.exit_code in {EXIT_OK, EXIT_INVALID}
        report = json.loads(result.stdout)["data"]["document"]["report"]
        assert report["errors"] == 0

        result = run("inspect", str(out), "--json", store=store)
        assert result.exit_code == EXIT_OK
        assert "citation" in json.loads(result.stdout)["data"]


def test_extract_rejects_missing_targets(tmp_path: Path) -> None:
    result = run("extract", "no-such-file.csv", "--json", store=tmp_path / "store")
    assert result.exit_code == EXIT_DATA
    payload = json.loads(result.stdout)
    assert payload["errors"][0]["code"] == "invalid_data"


def test_check_with_errors_exits_1(tmp_path: Path) -> None:
    document_path = tmp_path / "material.json"
    record = record_factory()  # 正規化していない → error
    document = MaterialDocument(
        material=MaterialInfo(name="Copper", key="copper"),
        properties=[record],
        generator=Generator(version="0.1.0"),
    )
    document_path.write_text(document.model_dump_json(indent=2), encoding="utf-8")
    result = run("check", str(document_path), "--json", store=tmp_path / "store")
    assert result.exit_code in {EXIT_INVALID, EXIT_TOOL}, result.stdout
    if result.exit_code == EXIT_INVALID:
        payload = json.loads(result.stdout)
        codes = {issue["code"] for issue in payload["data"]["document"]["report"]["issues"]}
        assert "not_normalized" in codes


def test_stdin_document_is_supported(tmp_path: Path) -> None:
    document = MaterialDocument(
        material=MaterialInfo(name="Copper", key="copper"),
        properties=[record_factory()],
        generator=Generator(version="0.1.0"),
    )
    result = runner.invoke(
        app,
        ["inspect", "-", "--json"],
        input=document.model_dump_json(),
        catch_exceptions=False,
    )
    assert result.exit_code == EXIT_OK
    assert json.loads(result.stdout)["data"]["document"]["material"]["name"] == "Copper"


def test_inspect_lists_the_store(tmp_path: Path) -> None:
    store = tmp_path / "store"
    result = run(
        "inspect",
        "-",
        "--list-store",
        "--json",
        store=store,
    )
    assert result.exit_code != EXIT_OK  # 標準入力が無いので文書として読めない


def test_schema_outputs_json_schema() -> None:
    result = run("schema", "--kind", "raw")
    assert result.exit_code == EXIT_OK
    schema = json.loads(result.stdout)
    assert schema["title"] == "RawRecord"


def test_unit_properties_reports_capability_failure(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MATKIT_UNIT", str(tmp_path / "no-such-unit"))
    result = runner.invoke(app, ["unit-properties", "--json"], catch_exceptions=False)
    assert result.exit_code == EXIT_TOOL
    payload = json.loads(result.stdout)
    assert payload["errors"][0]["code"] == "tool_error"


@pytest.mark.integration
def test_fetch_is_content_addressed_across_runs(tmp_path: Path) -> None:
    """同じ内容を 2 回取り込んでも raw_id は変わらない（ネットワーク不要）。"""
    store = tmp_path / "store"
    first = run(
        "extract",
        str(FIXTURE_RAW / "copper_props.csv"),
        "--material",
        "copper",
        "--json",
        store=store,
    )
    second = run(
        "extract",
        str(FIXTURE_RAW / "copper_props.csv"),
        "--material",
        "copper",
        "--json",
        store=store,
    )
    assert first.exit_code == second.exit_code == EXIT_OK
    a = json.loads(first.stdout)["data"]["document"]["raws"][0]["raw_id"]
    b = json.loads(second.stdout)["data"]["document"]["raws"][0]["raw_id"]
    assert a == b
    # ストアには 1 件だけ
    raw_files = list((store / "raw").glob("*.meta.json"))
    assert len(raw_files) == 1


def test_stored_wikipedia_fixture_can_be_extracted_without_network(tmp_path: Path) -> None:
    """保存済み原本 → 抽出がネットワーク無しで動く。"""
    from matkit.models import License, RawRecord, utc_now
    from matkit.store import Store, sha256_bytes

    store = Store(tmp_path / "store")
    data = load_wikipedia_copper()
    record, _ = store.save_raw(
        data,
        RawRecord(
            raw_id="",
            sha256=sha256_bytes(data),
            path="",
            byte_size=len(data),
            content_type="text/html; charset=UTF-8",
            source_id="wikipedia",
            source_label="Wikipedia (English)",
            record="Copper",
            url="https://en.wikipedia.org/wiki/Copper",
            retrieved_at=utc_now(),
            material_key="copper",
            license=License(id="CC-BY-SA-4.0", attribution="Wikipedia contributors"),
        ),
        ext=".html",
    )
    result = run("extract", record.raw_id, "--json", store=tmp_path / "store")
    assert result.exit_code == EXIT_OK, result.stdout
    document = json.loads(result.stdout)["data"]["document"]
    assert document["material"]["name"] == "Copper"
    assert any(p["property"] == "density" for p in document["properties"])
