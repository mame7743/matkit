"""デモストア（GUI 試用データ）の組み立てテスト。

ネットワークを使わない。`unit` が無い環境では正規化・評価の検証だけを飛ばす。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from matkit.config import Settings
from matkit.demo import build
from matkit.gui import create_server

from .test_gui import _request


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("demo") / "store"
    build(out, verbose=False)
    return out


def test_demo_builds_three_documents_and_a_profile(demo: Path) -> None:
    documents = sorted(path.name for path in (demo / "documents").glob("*.json"))
    assert documents == [
        "copper-local-csv.json",
        "copper-nist.json",
        "copper-wikipedia.json",
        "stainless-304-nist.json",
    ]
    profile = json.loads((demo / "studies" / "copper-study" / "profile.json").read_text())
    assert profile["schema_version"] == "0.1.0-draft"
    assert profile["revision"] == 1
    assert {item["property"] for item in profile["requirements"]} == {
        "density",
        "youngs_modulus",
        "thermal_conductivity",
        "specific_heat",
    }
    other = json.loads((demo / "studies" / "stainless-304-study" / "profile.json").read_text())
    assert other["material"]["key"] == "stainless-304"


def test_demo_documents_keep_correlations_and_provenance(demo: Path) -> None:
    nist = json.loads((demo / "documents" / "copper-nist.json").read_text())
    assert len(nist["correlations"]) == 7
    assert nist["material"]["key"] == "copper"
    for property_record in nist["properties"]:
        assert property_record["derivation"], "derived values must be marked"
        assert property_record["provenance"]["raw_id"].startswith("raw-")
    if nist["properties"]:
        temperatures = {
            condition["quantity"]["values"][0]
            for record in nist["properties"]
            for condition in record["conditions"]
            if condition["name"] == "temperature"
        }
        assert temperatures == {"300", "77.35"}


def test_demo_documents_are_verbatim_and_readable(demo: Path) -> None:
    data = json.loads((demo / "documents" / "copper-wikipedia.json").read_text())
    assert data["properties"], "the wikipedia demo document must carry extract rows"
    assert {item["severity"] for item in data["report"]["issues"]} <= {"warning", "info"}


def test_demo_store_is_visible_in_the_gui(demo: Path) -> None:
    settings = Settings(store_root=demo, offline=True)
    with create_server(settings, quiet=True) as server:
        status, payload = _request(server, "/api/documents", token=server.token)
        assert status == 200
        entries = payload["data"]["documents"]
        assert len(entries) == 4
        assert all(entry["error"] is None for entry in entries)
        assert all(entry["explicit"] is False for entry in entries)

        status, payload = _request(server, "/api/profiles", token=server.token)
        assert status == 200
        profiles = {item["profile_id"]: item for item in payload["data"]["profiles"]}
        assert profiles["copper-study"]["requirements"] == 4

        status, payload = _request(server, "/api/materials", token=server.token)
        assert status == 200
        materials = {item["key"]: item for item in payload["data"]["materials"]}
        assert {"copper", "stainless-304", "aluminum-6061-t6"} <= set(materials)
        assert len(materials["copper"]["documents"]) == 3
        assert len(materials["stainless-304"]["documents"]) == 1
        # カタログにあるが文書が無い材料も残る（隠さない）
        assert materials["aluminum-6061-t6"]["documents"] == []
