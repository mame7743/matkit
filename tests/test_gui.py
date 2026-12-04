"""GUI（ローカル HTTP サーバー）のテスト。

ネットワークに出ない: サーバーは 127.0.0.1 の空きポートで起動し、
テストはその場で HTTP を話す。`unit` を使う確認は、無ければ skip する。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from matkit import __version__
from matkit.config import Settings
from matkit.documents import Generator, load_document, raw_reference, save_document
from matkit.errors import ToolError
from matkit.gui import create_server
from matkit.models import MaterialDocument, MaterialInfo
from matkit.store import sha256_bytes
from matkit.unit_cli import UnitBridge

from .conftest import store_raw
from .helpers import record_factory

COPPER = MaterialInfo(name="Copper", key="copper", aliases=["Cu"], symbol="Cu")


def _request(
    server,
    path: str,
    *,
    method: str = "GET",
    token: str | None = None,
    body: Any = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    url = f"http://127.0.0.1:{server.port}{path}"
    data = None
    request_headers = {"Host": f"127.0.0.1:{server.port}"}
    if token is not None:
        request_headers["X-Matkit-Token"] = token
    if body is not None:
        data = json.dumps(body).encode()
        request_headers["Content-Type"] = "application/json"
    request_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - ループバック
            raw = response.read()
            status = response.status
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
        content_type = exc.headers.get("Content-Type", "")
    if "application/json" in content_type:
        return status, json.loads(raw)
    return status, raw.decode("utf-8", "replace")


@pytest.fixture
def gui_settings(tmp_path: Path) -> Settings:
    return Settings(store_root=tmp_path / "store", offline=True)


def build_copper_document(settings: Settings, path: Path) -> MaterialDocument:
    """CSV 原本を 1 件保存し、その来歴を持つ材料文書を作る（`unit` 非依存）。"""
    data = b"property,value,unit\nDensity,8.96,g/cm^3\n"
    raw = store_raw(
        settings.store,
        data,
        content_type="text/csv",
        material_key="copper",
        material_hint="Copper",
    )
    original = record_factory()
    original.provenance.raw_id = raw.raw_id
    original.provenance.raw_sha256 = raw.sha256
    document = MaterialDocument(
        material=COPPER,
        properties=[original],
        raws=[raw_reference(raw)],
        generator=Generator(version=__version__),
    )
    save_document(document, path)
    return document


@pytest.fixture
def copper_document_path(gui_settings: Settings, tmp_path: Path) -> Path:
    path = tmp_path / "copper.json"
    build_copper_document(gui_settings, path)
    return path


@pytest.fixture
def server(gui_settings: Settings, copper_document_path: Path):
    with create_server(gui_settings, documents=[copper_document_path], quiet=True) as running:
        yield running


def test_index_is_served_with_token_and_csp(server) -> None:
    status, body = _request(server, "/")
    assert status == 200
    assert server.token in body
    assert "matkit-token" in body
    assert "cdn" not in body.lower()


def test_api_requires_token(server) -> None:
    status, payload = _request(server, "/api/meta")
    assert status == 403
    assert payload["errors"][0]["code"] == "token_required"

    status, payload = _request(server, "/api/meta", token="wrong")
    assert status == 403


def test_api_rejects_foreign_host_header(server) -> None:
    status, payload = _request(
        server, "/api/meta", token=server.token, headers={"Host": "example.com"}
    )
    assert status == 403
    assert payload["errors"][0]["code"] == "host_not_allowed"


def test_meta_reports_scope_and_unimplemented_coverage(server) -> None:
    status, payload = _request(server, "/api/meta", token=server.token)
    assert status == 200
    data = payload["data"]
    assert data["gui_scope"] == "browse-and-settings"
    assert data["coverage"]["implemented"] is False
    assert data["offline"] is True


def test_documents_are_listed_and_opened_verbatim(server, copper_document_path: Path) -> None:
    status, payload = _request(server, "/api/documents", token=server.token)
    assert status == 200
    documents = payload["data"]["documents"]
    assert len(documents) == 1
    entry = documents[0]
    assert entry["error"] is None
    assert entry["properties"] > 0

    status, payload = _request(server, f"/api/documents/{entry['id']}", token=server.token)
    assert status == 200
    on_disk = load_document(copper_document_path)
    returned = payload["data"]["document"]
    assert returned == on_disk.model_dump(mode="json")
    assert payload["data"]["sha256"] == sha256_bytes(copper_document_path.read_bytes())
    # 原本はストアにあるが、内容は API から返さない
    assert payload["data"]["read_only"] is True
    raws = payload["data"]["raws"]
    assert raws and all(info["present"] for info in raws.values())
    for info in raws.values():
        assert "excerpt" not in info and "content" not in info


def test_unknown_document_is_404(server) -> None:
    status, payload = _request(server, "/api/documents/doc-nope", token=server.token)
    assert status == 404
    assert payload["errors"][0]["code"] == "document_not_found"


def test_path_traversal_is_rejected(server) -> None:
    status, payload = _request(server, "/api/documents/../../etc/passwd", token=server.token)
    assert status == 404
    status, _ = _request(server, "/static/../server.py")
    assert status == 404


def test_sources_expose_decisions(server) -> None:
    status, payload = _request(server, "/api/sources", token=server.token)
    assert status == 200
    declared = {item["id"]: item for item in payload["data"]["declared"]}
    assert declared["matweb"]["status"] == "rejected"
    assert declared["matweb"]["decision"]["reasons"]
    assert declared["wikipedia"]["adapter"] is True
    assert declared["materials_project"]["adapter"] is False


def test_settings_view_is_read_only(server) -> None:
    status, payload = _request(server, "/api/settings", token=server.token)
    assert status == 200
    data = payload["data"]
    assert data["editable"] is False
    assert data["offline"] is True
    assert "note" in data


def test_profile_roundtrip_and_revision_conflict(server) -> None:
    profile = {
        "schema_version": "0.1.0-draft",
        "profile_id": "copper-study",
        "revision": 1,
        "title": "銅の調査",
        "material": {"key": "copper", "standard": "UNS", "grade": "C10100"},
        "requirements": [
            {
                "property": "thermal_conductivity",
                "temperature": {"kind": "point", "value": "20", "unit": "°C"},
                "allowed_value_basis": ["measured"],
            }
        ],
    }
    status, payload = _request(
        server, "/api/profiles/copper-study", method="PUT", token=server.token, body=profile
    )
    assert status == 200, payload
    assert payload["data"]["profile"]["revision"] == 1

    status, _ = _request(
        server, "/api/profiles/copper-study", method="PUT", token=server.token, body=profile
    )
    assert status == 409

    status, payload = _request(
        server,
        "/api/profiles/copper-study",
        method="PUT",
        token=server.token,
        body={**profile, "revision": 2},
    )
    assert status == 200
    assert payload["data"]["profile"]["revision"] == 2

    status, payload = _request(server, "/api/profiles/copper-study", token=server.token)
    assert status == 200
    assert payload["data"]["profile"]["revision"] == 2

    status, payload = _request(server, "/api/profiles", token=server.token)
    assert [item["profile_id"] for item in payload["data"]["profiles"]] == ["copper-study"]


def test_profile_validation_errors(server) -> None:
    base = {
        "schema_version": "0.1.0-draft",
        "profile_id": "bad",
        "revision": 1,
        "requirements": [],
    }
    cases = [
        {"temperature": {"kind": "point", "unit": "K"}},  # value なし
        {"allowed_value_basis": []},
        {"property": ""},
    ]
    for extra in cases:
        body = {**base, "requirements": [{"property": "density", **extra}]}
        status, payload = _request(
            server, "/api/profiles/bad", method="PUT", token=server.token, body=body
        )
        assert status == 400, extra
        assert payload["errors"][0]["code"] == "invalid_profile"

    status, payload = _request(
        server,
        "/api/profiles/bad",
        method="PUT",
        token=server.token,
        body={**base, "schema_version": "9.9.9"},
    )
    assert status == 400


def test_profile_writes_stay_inside_the_store(server, gui_settings: Settings) -> None:
    profile = {
        "schema_version": "0.1.0-draft",
        "profile_id": "copper-study",
        "revision": 1,
        "requirements": [],
    }
    _request(server, "/api/profiles/copper-study", method="PUT", token=server.token, body=profile)
    path = gui_settings.store.profile_path("copper-study")
    assert path.is_file()
    assert gui_settings.store.studies_dir in path.parents


def test_put_rejects_foreign_origin(server) -> None:
    status, payload = _request(
        server,
        "/api/profiles/x",
        method="PUT",
        token=server.token,
        body={"schema_version": "0.1.0-draft", "profile_id": "x", "revision": 1},
        headers={"Origin": "http://evil.example"},
    )
    assert status == 403
    assert payload["errors"][0]["code"] == "origin_not_allowed"


def test_unit_check_uses_the_local_binary(server) -> None:
    try:
        UnitBridge.discover().probe()
    except ToolError as exc:  # pragma: no cover - 環境依存
        pytest.skip(f"unit CLI is unavailable: {exc.message}")
    status, payload = _request(server, "/api/unit/check", method="POST", token=server.token)
    assert status == 200
    data = payload["data"]
    assert data["ok"] is True
    assert data["properties"]


def test_unreadable_document_is_reported_not_hidden(gui_settings: Settings, tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with create_server(gui_settings, documents=[broken], quiet=True) as running:
        status, payload = _request(running, "/api/documents", token=running.token)
        assert status == 200
        entry = payload["data"]["documents"][0]
        assert entry["error"]
        status, payload = _request(running, f"/api/documents/{entry['id']}", token=running.token)
        assert status == 422


def test_store_documents_are_discovered_without_flags(
    gui_settings: Settings, tmp_path: Path
) -> None:
    document = build_copper_document(gui_settings, tmp_path / "copper.json")
    gui_settings.store.save_material("copper", document.model_dump(mode="json"))

    with create_server(gui_settings, quiet=True) as running:
        status, payload = _request(running, "/api/documents", token=running.token)
        assert status == 200
        assert payload["data"]["documents"]
        assert payload["data"]["documents"][0]["explicit"] is False


def test_url_uses_brackets_for_ipv6(gui_settings: Settings) -> None:
    try:
        with create_server(gui_settings, host="::1", quiet=True) as running:
            assert running.url.startswith("http://[::1]:")
            status, _ = _request(
                running,
                "/api/meta",
                token=running.token,
                headers={"Host": f"[::1]:{running.port}"},
            )
            assert status == 200
    except OSError as exc:  # pragma: no cover - IPv6 無効環境
        pytest.skip(f"IPv6 loopback is unavailable: {exc}")


# --- 材料・ローカル記録・エージェント ---


def test_materials_cover_catalogue_and_documents(server, gui_settings: Settings) -> None:
    profile = {
        "schema_version": "0.1.0-draft",
        "profile_id": "aluminium-study",
        "revision": 1,
        "material": {"key": "aluminum-6061-t6", "standard": "UNS", "grade": "A96061"},
        "requirements": [],
    }
    _request(
        server, "/api/profiles/aluminium-study", method="PUT", token=server.token, body=profile
    )
    status, payload = _request(server, "/api/materials", token=server.token)
    assert status == 200
    materials = {item["key"]: item for item in payload["data"]["materials"]}
    # カタログの全材料が出る（文書が無くても隠さない）
    assert {"copper", "stainless-304", "aluminum-6061-t6"} <= set(materials)
    copper = materials["copper"]
    assert copper["catalogued"] is True
    assert len(copper["documents"]) == 1
    assert copper["properties"]["density"]["total"] == 1
    assert copper["properties"]["density"]["derived"] == 0
    assert copper["links"] and copper["links"][0]["source"] in {"wikipedia", "nist_trc"}
    aluminium = materials["aluminum-6061-t6"]
    assert aluminium["documents"] == []
    assert aluminium["profiles"] == ["aluminium-study"]
    # グレードはカタログの記載を使い、調査設定の入力で上書きしない
    assert aluminium["grades"] == ["6061-T6"]
    assert aluminium["uns"]
    assert payload["data"]["note"]


def test_materials_separate_derived_counts(server) -> None:
    status, payload = _request(server, "/api/materials", token=server.token)
    copper = next(item for item in payload["data"]["materials"] if item["key"] == "copper")
    required = copper["required_properties"]
    assert set(required) == set(payload["data"]["required_properties"])
    assert required["density"]["total"] == 1
    assert required["thermal_conductivity"]["total"] == 0


def test_local_source_records_do_not_enable_fetching(server, gui_settings: Settings) -> None:
    record = {
        "schema_version": "0.1.0-draft",
        "id": "jx-nmm-pdf",
        "name": "JX金属 技術資料",
        "kind": "pdf",
        "url": "https://www.jx-nmm.com/guide/",
        "license": None,
        "status": "candidate",
        "notes": ["手元に PDF がある。自動取得の許諾は未確認"],
    }
    status, payload = _request(
        server, "/api/sources/local", method="POST", token=server.token, body=record
    )
    assert status == 200
    assert "有効化されない" in payload["data"]["note"]

    status, payload = _request(server, "/api/sources", token=server.token)
    assert [item["id"] for item in payload["data"]["local"]] == ["jx-nmm-pdf"]
    assert payload["data"]["local_note"]
    # ローカル記録は CLI の取得対象にはならない
    from matkit.errors import UsageError
    from matkit.sources import get_source

    with pytest.raises(UsageError):
        get_source("jx-nmm-pdf", gui_settings)

    status, payload = _request(
        server, "/api/sources/local/jx-nmm-pdf", method="DELETE", token=server.token
    )
    assert status == 200
    status, payload = _request(server, "/api/sources", token=server.token)
    assert payload["data"]["local"] == []


def test_local_source_validation_and_conflict(server, gui_settings: Settings) -> None:
    bad = [
        {"id": "Bad Id", "name": "x"},
        {"id": "ok", "name": ""},
        {"id": "ok", "name": "x", "url": "ftp://example.org/x"},
        {"id": "ok", "name": "x", "kind": "unknown"},
    ]
    for body in bad:
        status, payload = _request(
            server,
            "/api/sources/local",
            method="POST",
            token=server.token,
            body={"schema_version": "0.1.0-draft", **body},
        )
        assert status == 400, body
        assert payload["errors"][0]["code"] == "invalid_source"

    gui_settings.store.local_sources_path.write_text("{broken", encoding="utf-8")
    status, payload = _request(
        server,
        "/api/sources/local",
        method="POST",
        token=server.token,
        body={"schema_version": "0.1.0-draft", "id": "ok", "name": "x"},
    )
    assert status == 409
    assert payload["errors"][0]["code"] == "local_sources_unreadable"

    status, payload = _request(server, "/api/sources", token=server.token)
    assert payload["data"]["local_unreadable"]


def test_local_source_write_requires_same_origin(server) -> None:
    status, payload = _request(
        server,
        "/api/sources/local",
        method="POST",
        token=server.token,
        body={"schema_version": "0.1.0-draft", "id": "ok", "name": "x"},
        headers={"Origin": "http://evil.example"},
    )
    assert status == 403


def test_agents_inventory_is_read_only(server) -> None:
    status, payload = _request(server, "/api/agents", token=server.token)
    assert status == 200
    data = payload["data"]
    assert data["skills"] and data["skills"][0]["path"].endswith("SKILL.md")
    assert data["cli"]["commands"]
    assert any(item["code"] == 4 for item in data["cli"]["exit_codes"])
    assert data["implemented"] == {
        "operator": True,
        "extractor": False,
        "mcp": False,
        "rag": False,
    }
    assert any("LLM" in limit for limit in data["limits"])
    assert data["extractors"] and data["extractors"][0]["records"] >= 1


def test_validation_messages_are_compact(server) -> None:
    status, payload = _request(
        server,
        "/api/sources/local",
        method="POST",
        token=server.token,
        body={"schema_version": "0.1.0-draft", "id": "Bad Id", "name": "x"},
    )
    assert status == 400
    message = payload["errors"][0]["message"]
    assert "pydantic" not in message.lower()
    assert "for further information" not in message.lower()
    assert "\n" not in message
