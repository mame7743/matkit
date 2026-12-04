"""同梱 JSON Schema がモデルと一致していること（ドリフト検出）。"""

from __future__ import annotations

import json
from pathlib import Path

from matkit.models import MaterialDocument, RawRecord

SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"


def _load(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def test_material_schema_matches_the_model() -> None:
    assert _load("material.schema.json") == json.loads(
        json.dumps(MaterialDocument.model_json_schema(), ensure_ascii=False)
    )


def test_raw_schema_matches_the_model() -> None:
    assert _load("raw.schema.json") == json.loads(
        json.dumps(RawRecord.model_json_schema(), ensure_ascii=False)
    )


def test_schemas_declare_the_version_and_provenance() -> None:
    material = _load("material.schema.json")
    properties = material["$defs"]["PropertyRecord"]["properties"]
    assert "provenance" in properties
    assert "normalized" in properties
    assert "validation" in properties
    provenance = material["$defs"]["Provenance"]["properties"]
    for field in ("raw_id", "raw_sha256", "source_id", "locator", "extractor", "license"):
        assert field in provenance
