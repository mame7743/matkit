"""UI 非依存のワークスペース（Web / Qt 共通の読み書き）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from matkit.config import Settings
from matkit.demo import build
from matkit.errors import UsageError
from matkit.sources import get_source
from matkit.workspace import Workspace, WorkspaceError


@pytest.fixture(scope="module")
def demo_store(tmp_path_factory) -> Settings:
    root = tmp_path_factory.mktemp("ws") / "store"
    build(root, verbose=False)
    return Settings(store_root=root, offline=True)


@pytest.fixture()
def workspace(demo_store: Settings) -> Workspace:
    return Workspace(settings=demo_store, documents_paths=[])


def test_meta_declares_scope_and_no_network(workspace: Workspace) -> None:
    meta = workspace.meta()
    assert meta["network"] == "disabled"
    assert meta["gui_scope"] == "browse-and-settings"
    # Coverage は CLI で算定できるが、この画面（GUI の meta）では表示しない。
    assert meta["coverage"]["implemented"] is True
    assert meta["coverage"]["cli"] == "matkit coverage"


def test_documents_are_discovered_and_payload_is_verbatim(workspace: Workspace) -> None:
    entries = workspace.documents()
    assert len(entries) == 4
    assert all(entry.explicit is False for entry in entries)
    entry = next(item for item in entries if item.document and item.document.correlations)
    payload = workspace.document_payload(entry.id)
    assert payload["read_only"] is True
    assert payload["document"] == entry.document.model_dump(mode="json")
    assert payload["raws"]


def test_missing_document_error_has_ui_metadata(workspace: Workspace) -> None:
    with pytest.raises(WorkspaceError) as excinfo:
        workspace.document_payload("doc-nope")
    assert excinfo.value.code == "document_not_found"
    assert excinfo.value.status == 404


def test_materials_cover_all_catalogued_materials(workspace: Workspace) -> None:
    data = workspace.materials()
    materials = {item["key"]: item for item in data["materials"]}
    assert {"copper", "stainless-304", "aluminum-6061-t6"} <= set(materials)
    assert len(materials["copper"]["documents"]) == 3
    assert materials["aluminum-6061-t6"]["documents"] == []
    assert materials["copper"]["required_properties"]["density"]["total"] == 2


def test_local_source_records_are_not_fetchable(workspace: Workspace) -> None:
    result = workspace.save_local_source(
        {
            "schema_version": "0.1.0-draft",
            "id": "jx-nmm-pdf",
            "name": "JX金属 技術資料",
            "kind": "pdf",
            "url": "https://www.jx-nmm.com/guide/",
            "notes": ["手元に PDF がある"],
        }
    )
    assert "有効化されない" in result["note"]
    assert [item["id"] for item in workspace.sources()["local"]] == ["jx-nmm-pdf"]
    with pytest.raises(UsageError):
        get_source("jx-nmm-pdf", workspace.settings)
    workspace.delete_local_source("jx-nmm-pdf")
    assert workspace.sources()["local"] == []


def test_local_source_errors_are_typed(workspace: Workspace) -> None:
    with pytest.raises(WorkspaceError) as excinfo:
        workspace.save_local_source({"id": "Bad Id", "name": "x"})
    assert excinfo.value.code == "invalid_source"
    assert excinfo.value.status == 400
    assert "for further information" not in excinfo.value.message.lower()

    with pytest.raises(WorkspaceError) as excinfo:
        workspace.delete_local_source("nope")
    assert excinfo.value.status == 404


def test_profile_revision_conflict_is_typed(workspace: Workspace) -> None:
    profile = workspace.profile("copper-study")
    with pytest.raises(WorkspaceError) as excinfo:
        workspace.save_profile({**profile, "revision": profile["revision"]})
    assert excinfo.value.code == "revision_conflict"
    assert excinfo.value.status == 409


def test_profile_update_increments_revision(workspace: Workspace) -> None:
    profile = workspace.profile("copper-study")
    saved = workspace.save_profile({**profile, "revision": profile["revision"] + 1})
    assert saved["profile"]["revision"] == profile["revision"] + 1
    assert workspace.profile("copper-study")["revision"] == profile["revision"] + 1


def test_broken_profile_file_is_reported_not_hidden(demo_store: Settings) -> None:
    path = demo_store.store.profile_path("copper-study")
    original = path.read_text(encoding="utf-8")
    try:
        path.write_text("{broken", encoding="utf-8")
        workspace = Workspace(settings=demo_store, documents_paths=[])
        invalid = [item for item in workspace.profiles() if item.get("invalid")]
        assert invalid and invalid[0]["profile_id"] == "copper-study"
        with pytest.raises(WorkspaceError) as excinfo:
            workspace.save_profile({"profile_id": "copper-study", "revision": 1})
        assert excinfo.value.code == "profile_unreadable"
        assert excinfo.value.status == 409
    finally:
        path.write_text(original, encoding="utf-8")


def test_agents_inventory_shape(workspace: Workspace) -> None:
    data = workspace.agents()
    assert data["skills"][0]["path"].endswith("SKILL.md")
    assert data["implemented"]["extractor"] is False
    assert any(item["code"] == 4 for item in data["cli"]["exit_codes"])


def test_explicit_documents_are_marked(workspace: Workspace, demo_store: Settings) -> None:
    path = demo_store.store.documents_dir / "copper-nist.json"
    explicit = Workspace(settings=demo_store, documents_paths=[path])
    entries = [entry for entry in explicit.documents() if entry.path == path.resolve()]
    assert entries and entries[0].explicit is True


def test_documents_dir_is_scanned(tmp_path: Path, workspace: Workspace) -> None:
    # 保存先の documents/*.json が一覧に入る（--document 指定なしでも開ける）
    names = {entry.path.name for entry in workspace.documents()}
    assert "copper-nist.json" in names


def test_settings_report_origin_of_each_value(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MATKIT_STORE", str(tmp_path / "from-env"))
    workspace = Workspace(settings=Settings.from_env(), documents_paths=[])
    view = workspace.settings_view()
    assert view["sources"]["store"] == "環境変数 MATKIT_STORE"
    assert view["sources"]["unit"] == "PATH から自動"
    assert "通信しない" in view["note"]

    from_env = Settings.from_env(store_root=tmp_path / "cli", store_origin="コマンドライン --store")
    view = Workspace(settings=from_env, documents_paths=[]).settings_view()
    assert view["sources"]["store"] == "コマンドライン --store"


def test_validation_messages_are_japanese(workspace: Workspace) -> None:
    with pytest.raises(WorkspaceError) as excinfo:
        workspace.save_local_source({"id": "Bad Id", "name": "x"})
    message = excinfo.value.message
    assert "ID は英小文字" in message
    assert "Value error" not in message
    assert "[type=" not in message
    assert "validation error for" not in message

    with pytest.raises(WorkspaceError) as excinfo:
        workspace.save_profile(
            {
                "profile_id": "x",
                "revision": 1,
                "requirements": [
                    {"property": "density", "temperature": {"kind": "point", "unit": "K"}}
                ],
            }
        )
    assert "点" in excinfo.value.message
