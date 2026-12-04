"""収集元アダプターとアクセス方針（robots.txt・ライセンス・オフライン）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from matkit.config import (
    catalog_materials,
    data_dir,
    load_catalog,
    load_plausibility,
    load_property_aliases,
    load_sources,
    material_links,
    resolve_material,
    source_definitions,
)
from matkit.errors import AccessDenied, DataError, OfflineError, UsageError
from matkit.sources import FetchOptions, all_sources, get_source, resolve_source_id
from matkit.sources import http as source_http

DISALLOW_ALL = "User-agent: *\nDisallow: /\n"
ALLOW_ALL = "User-agent: *\nAllow: /\n"


def test_bundled_data_files_are_loadable() -> None:
    assert data_dir().is_dir()
    assert load_catalog()["materials"]
    assert load_sources()["sources"]
    assert load_property_aliases()["aliases"]
    assert load_plausibility()["bounds"]


def test_every_source_declares_license_and_access_policy() -> None:
    for source_id, definition in source_definitions().items():
        assert definition["license"]["id"], source_id
        assert "notes" in definition["access"], source_id
        assert definition["coverage"], source_id


def test_catalog_entries_carry_urls_and_sources() -> None:
    for material in catalog_materials():
        assert material["key"] and material["name"]
        assert material["links"], material["key"]
        for link in material["links"]:
            assert link["source"] in source_definitions()
            assert link["url"].startswith("https://")


def test_resolve_material_uses_aliases() -> None:
    assert resolve_material("Cu")["key"] == "copper"
    assert resolve_material("copper")["key"] == "copper"
    assert resolve_material("銅")["key"] == "copper"
    assert resolve_material("unobtainium") is None


def test_material_links_filter_by_source() -> None:
    copper = resolve_material("Cu")
    assert material_links(copper, "wikipedia")
    assert material_links(copper, "nope") == []


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://en.wikipedia.org/wiki/Copper", "wikipedia"),
        ("https://example.invalid/data.csv", "url"),
        ("tests/fixtures/raw/copper_props.csv", "file"),
    ],
)
def test_resolve_source_id_from_url(settings, url: str, expected: str) -> None:
    settings.store_root.mkdir(parents=True, exist_ok=True)
    assert resolve_source_id(settings, source_id=None, url=url) == expected


def test_resolve_source_id_requires_source_without_url(settings) -> None:
    with pytest.raises(UsageError, match="--source is required"):
        resolve_source_id(settings, source_id=None, url=None)


def test_sources_describe_their_terms(settings) -> None:
    described = {source.id: source.describe() for source in all_sources(settings)}
    wikipedia = described["wikipedia"]
    assert wikipedia["license"]["id"] == "CC-BY-SA-4.0"
    assert wikipedia["license"]["redistribution"] == "allowed-with-attribution"
    assert wikipedia["terms_url"].startswith("https://foundation.wikimedia.org/")
    assert described["file"]["requires_network"] is False


def test_user_agent_gets_version_and_contact(settings, monkeypatch) -> None:
    monkeypatch.setenv("MATKIT_CONTACT", "someone@example.com")
    from matkit.config import Settings

    local = Settings.from_env(store_root=settings.store_root)
    agent = local.user_agent("matkit/{version} (+https://example)")
    assert "matkit/0.1.0" in agent
    assert "someone@example.com" in agent


def test_robots_disallow_blocks_the_fetch(settings, monkeypatch) -> None:
    monkeypatch.setattr(source_http, "_fetch_robots", lambda *a, **k: DISALLOW_ALL)
    source = get_source("wikipedia", settings)
    called = {"get": False}

    def fake_get(*args, **kwargs):
        called["get"] = True
        raise AssertionError("polite_get must not be called when robots disallows")

    monkeypatch.setattr("matkit.sources.wikipedia.polite_get", fake_get)
    with pytest.raises(AccessDenied):
        source.fetch(FetchOptions(material="Cu"))
    assert called["get"] is False


def test_robots_allow_records_the_rule(settings, monkeypatch) -> None:
    monkeypatch.setattr(source_http, "_fetch_robots", lambda *a, **k: ALLOW_ALL)
    allowed, rule, notes = source_http.check_robots(
        settings, "https://en.wikipedia.org/wiki/Copper", "matkit/0.1"
    )
    assert allowed is True
    assert rule and "allow" in rule
    assert notes == []


def test_robots_uses_the_cache(settings) -> None:
    path = settings.store.cache_path("robots", "en.wikipedia.org.txt")
    path.write_text(DISALLOW_ALL, encoding="utf-8")
    with pytest.raises(AccessDenied):
        source_http.check_robots(settings, "https://en.wikipedia.org/wiki/Copper", "matkit/0.1")


def test_empty_robots_means_no_restriction(settings, monkeypatch) -> None:
    monkeypatch.setattr(source_http, "_fetch_robots", lambda *a, **k: "")
    allowed, rule, notes = source_http.check_robots(
        settings, "https://en.wikipedia.org/wiki/Copper", "matkit/0.1"
    )
    assert allowed is True
    # 「制限の宣言なし」も判定結果として残す（未確認と区別する）。
    assert rule and "no restrictions" in rule
    assert notes


def test_offline_mode_blocks_http(settings) -> None:
    from matkit.config import Settings

    offline = Settings.from_env(store_root=settings.store_root, offline=True)
    with pytest.raises(Exception) as excinfo:
        source_http.polite_get(
            offline, "https://example.invalid/x", user_agent="matkit", min_interval_s=0
        )
    assert "offline" in str(excinfo.value)


def test_file_source_reads_a_local_file_without_network(settings, csv_path: Path) -> None:
    source = get_source("file", settings)
    fetched = source.fetch(FetchOptions(url=str(csv_path), license_id="CC0-1.0", material="copper"))
    assert fetched.data == csv_path.read_bytes()
    assert fetched.content_type == "text/csv"
    assert fetched.license.id == "CC0-1.0"
    # 宣言値と利用者の指定が食い違う場合は note を残す。
    assert "overridden by the user" in (fetched.license.notes or "")
    assert fetched.access.robots_checked is False


def test_file_source_requires_a_path(settings) -> None:
    with pytest.raises(UsageError):
        get_source("file", settings).fetch(FetchOptions(material="copper"))


def test_file_source_reports_missing_files(settings, tmp_path: Path) -> None:
    with pytest.raises(DataError, match="file not found"):
        get_source("file", settings).fetch(FetchOptions(url=str(tmp_path / "nope.csv")))


def test_wikipedia_source_offline_reuses_a_stored_raw(settings, wiki_raw) -> None:
    from matkit.config import Settings

    offline = Settings.from_env(store_root=settings.store_root, offline=True)
    fetched = get_source("wikipedia", offline).fetch(FetchOptions(material="Cu"))
    assert fetched.from_cache is True
    assert fetched.url == "https://en.wikipedia.org/wiki/Copper"
    assert any("offline" in note for note in fetched.notes)


def test_wikipedia_source_offline_without_a_stored_raw(settings) -> None:
    from matkit.config import Settings

    offline = Settings.from_env(store_root=settings.store_root, offline=True)
    with pytest.raises(OfflineError):
        get_source("wikipedia", offline).fetch(FetchOptions(material="Cu"))


def test_wikipedia_fetch_requires_a_catalogued_material(settings) -> None:
    with pytest.raises(Exception) as excinfo:
        get_source("wikipedia", settings).fetch(FetchOptions(material="unobtainium"))
    assert "catalog" in str(excinfo.value)


def test_generic_url_source_requires_a_url(settings) -> None:
    with pytest.raises(UsageError):
        get_source("url", settings).fetch(FetchOptions())


# --- 採用判定（status / decision）の機械可読化 ---


def test_every_declaration_states_its_status() -> None:
    for source_id, definition in source_definitions().items():
        status = definition.get("status", "adopted")
        assert status in {"adopted", "candidate", "rejected"}, source_id


def test_non_adopted_sources_record_reasons_and_evidence() -> None:
    for source_id, definition in source_definitions().items():
        if definition.get("status", "adopted") == "adopted":
            continue
        decision = definition.get("decision") or {}
        assert decision.get("verdict"), source_id
        assert decision.get("reasons"), source_id
        assert decision.get("evidence"), source_id
        assert decision.get("date"), source_id


def test_adopted_sources_have_adapters(settings) -> None:
    from matkit.config import adopted_source_ids
    from matkit.sources import available_source_ids

    assert set(adopted_source_ids()) == set(available_source_ids())


def test_candidate_source_declares_its_requirements() -> None:
    definition = source_definitions()["materials_project"]
    assert definition["status"] == "candidate"
    assert definition["requirements"]["env"] == ["MATKIT_MP_API_KEY"]


def test_rejected_source_cannot_be_fetched(settings) -> None:
    for source_id in ("matweb", "aist_tpds", "vendor_pdf", "aflow"):
        with pytest.raises(UsageError) as excinfo:
            get_source(source_id, settings)
        assert "not adopted" in excinfo.value.message


def test_candidate_source_cannot_be_fetched(settings) -> None:
    with pytest.raises(UsageError) as excinfo:
        get_source("materials_project", settings)
    assert "candidate" in excinfo.value.message


def test_fetching_a_blocked_source_does_not_touch_the_network(settings, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("no network access is allowed for a blocked source")

    monkeypatch.setattr(source_http, "polite_get", boom)
    with pytest.raises(UsageError):
        get_source("matweb", settings)


def test_source_block_reason_is_none_for_adopted_sources() -> None:
    from matkit.sources import source_block_reason

    assert source_block_reason("wikipedia") is None
    assert source_block_reason("nist_trc") is None
    assert source_block_reason("matweb")
