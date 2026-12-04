"""材料一覧と AI エージェント向けの棚卸し（Web / Qt 共通）。

どちらも**表示用の集計**であり、適合判定（Coverage）は行わない。件数は
「その資料から何件抽出したか」であって「要求を満たしたか」ではない。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from matkit.config import catalog_materials, material_links, source_definitions, source_status
from matkit.models import MaterialDocument

#: 初期対象の 8 項目（`docs/09-coverage.md`）。件数の目安としてだけ使う。
REQUIRED_PROPERTIES = (
    "density",
    "youngs_modulus",
    "poisson_ratio",
    "thermal_expansion",
    "thermal_conductivity",
    "specific_heat",
    "yield_strength",
    "tensile_strength",
)

_KIND_BY_SOURCE_KIND = {
    "html": "html",
    "html+csv": "html",
    "api": "api",
    "pdf": "pdf",
    "csv": "csv",
    "file": "file",
}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-") or "unknown"


def material_inventory(
    documents: list[tuple[str, str, MaterialDocument | None]],
    profiles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """カタログ・材料文書・プロファイルに現れる材料をまとめる。

    `documents` は (document_id, path, MaterialDocument|None)。
    """
    materials: dict[str, dict[str, Any]] = {}

    def entry_for(key: str) -> dict[str, Any]:
        if key not in materials:
            materials[key] = {
                "key": key,
                "name": None,
                "symbol": None,
                "material_class": None,
                "uns": None,
                "grades": [],
                "catalogued": False,
                "catalog_note": None,
                "links": [],
                "documents": [],
                "properties": {},
                "correlations": 0,
                "profiles": [],
                "sources": [],
            }
        return materials[key]

    for item in catalog_materials():
        key = str(item.get("key") or _slug(str(item.get("name"))))
        material = entry_for(key)
        material.update(
            {
                "name": str(item.get("name") or key),
                "symbol": item.get("symbol"),
                "material_class": item.get("class"),
                "uns": item.get("uns"),
                "grades": list(item.get("grades", [])),
                "catalogued": True,
                "catalog_note": " / ".join(str(note) for note in item.get("notes", [])) or None,
                "links": [
                    {
                        "source": link.get("source"),
                        "kind": link.get("kind"),
                        "url": link.get("url"),
                        "record": link.get("record"),
                        "verified": bool(link.get("verified")),
                        "note": link.get("note"),
                    }
                    for link in material_links(item)
                ],
            }
        )

    for document_id, path, document in documents:
        if document is None:
            continue
        key = document.material.key or _slug(document.material.name)
        material = entry_for(key)
        if material["name"] is None:
            material["name"] = document.material.name
        for field_name in ("symbol", "uns"):
            if material[field_name] is None and getattr(document.material, field_name, None):
                material[field_name] = getattr(document.material, field_name)
        if not material["grades"] and document.material.grade:
            material["grades"] = [document.material.grade]
        properties = material["properties"]
        for record in document.properties:
            key_of_property = record.property or "unmapped"
            bucket = properties.setdefault(key_of_property, {"total": 0, "derived": 0})
            bucket["total"] += 1
            if record.derivation is not None:
                bucket["derived"] += 1
        material["correlations"] += len(document.correlations)
        report = document.report
        material["documents"].append(
            {
                "id": document_id,
                "path": path,
                "properties": len(document.properties),
                "correlations": len(document.correlations),
                "errors": report.errors if report else None,
                "warnings": report.warnings if report else None,
                "updated_at": document.updated_at.isoformat(),
                "sources": sorted({ref.source_id for ref in document.raws}),
            }
        )
        for source_id in {ref.source_id for ref in document.raws}:
            if source_id not in material["sources"]:
                material["sources"].append(source_id)

    for profile in profiles:
        material_info = profile.get("material") or {}
        key = material_info.get("key")
        if not key and material_info.get("name"):
            key = _slug(str(material_info["name"]))
        if not key:
            continue
        material = entry_for(key)
        if material["name"] is None:
            material["name"] = material_info.get("name") or key
        if not material["grades"] and material_info.get("grade"):
            material["grades"] = [material_info["grade"]]
        if material["uns"] is None and material_info.get("standard") and material_info.get("grade"):
            material["uns"] = f"{material_info['standard']} {material_info['grade']}"
        if profile.get("profile_id") not in material["profiles"]:
            material["profiles"].append(profile.get("profile_id"))

    result = []
    for key in sorted(materials):
        material = materials[key]
        material["name"] = material["name"] or key
        material["sources"] = sorted(material["sources"])
        material["required_properties"] = {
            prop: material["properties"].get(prop, {"total": 0, "derived": 0})
            for prop in REQUIRED_PROPERTIES
        }
        result.append(material)
    return result


def source_inventory() -> list[dict[str, Any]]:
    """同梱の収集元定義を、取得経路の種別と実装状況で整理する（判定は付け替えない）。"""
    items = []
    for source_id, definition in sorted(source_definitions().items()):
        kind = str(definition.get("kind", ""))
        items.append(
            {
                "id": source_id,
                "name": definition.get("name"),
                "kind": kind,
                "route": _KIND_BY_SOURCE_KIND.get(kind, "other"),
                "status": source_status(definition),
                "coverage": definition.get("coverage"),
                "license": definition.get("license"),
                "terms_url": definition.get("terms_url"),
                "access": definition.get("access"),
                "decision": definition.get("decision"),
                "requirements": definition.get("requirements"),
                "adapter": source_status(definition) == "adopted",
                "fetch_enabled": source_status(definition) == "adopted",
                "note": (
                    "取得は CLI の宣言とアダプターで決まる。GUI のローカル記録では有効化されない"
                ),
            }
        )
    return items


def _skills_dir() -> Path:
    """同梱の `skills/` を探す（インストール形態が違っても落ちないようにする）。"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "skills"
        if candidate.is_dir() and any(candidate.glob("*/SKILL.md")):
            return candidate
    return here.parent / "skills"


def _skill_entries() -> list[dict[str, Any]]:
    """同梱の Agent Skill（`skills/*/SKILL.md`）を読む。無ければ空。"""
    skills_dir = _skills_dir()
    entries = []
    for path in sorted(skills_dir.glob("*/SKILL.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        meta: dict[str, str] = {}
        if text.startswith("---"):
            frontmatter = text.split("---", 2)[1]
            for line in frontmatter.splitlines():
                key, _, value = line.partition(":")
                if key.strip() in {"name", "description"} and value.strip():
                    meta[key.strip()] = value.strip()
        entries.append(
            {
                "name": meta.get("name", path.parent.name),
                "description": meta.get("description"),
                "path": str(path.relative_to(skills_dir.parent)),
            }
        )
    return entries


def agent_inventory(
    documents: list[tuple[str, str, MaterialDocument | None]],
) -> dict[str, Any]:
    """エージェント連携の現状（読み取り専用）。LLM の実行や設定は扱わない。"""
    extractors: dict[str, dict[str, Any]] = {}
    for _, _, document in documents:
        if document is None:
            continue
        used: set[str] = set()
        for item in list(document.properties) + list(document.correlations):
            extractor = item.provenance.extractor
            bucket = extractors.setdefault(
                extractor, {"id": extractor, "documents": 0, "records": 0}
            )
            bucket["records"] += 1
            used.add(extractor)
        for extractor in used:
            extractors[extractor]["documents"] += 1

    from matkit.cli import app  # 循環 import を避けるためここで読む

    commands = sorted(
        {command.name for command in app.registered_commands if command.name}
        | ({"gui"} if any(c.name == "gui" for c in app.registered_commands) else set())
    )

    return {
        "skills": _skill_entries(),
        "extractors": sorted(extractors.values(), key=lambda item: item["id"]),
        "cli": {
            "commands": commands,
            "json_envelope": "{schema_version, command, ok, data, warnings, errors}",
            "exit_codes": [
                {"code": 0, "meaning": "成功"},
                {"code": 1, "meaning": "check が error（--strict では warning も）"},
                {"code": 2, "meaning": "引数・サブコマンドの誤り"},
                {"code": 3, "meaning": "入力データの誤り"},
                {"code": 4, "meaning": "収集元・ネットワーク・アクセス方針"},
                {"code": 5, "meaning": "抽出の失敗"},
                {"code": 6, "meaning": "外部ツール unit の問題"},
                {"code": 70, "meaning": "matkit 自身の想定外"},
                {"code": 130, "meaning": "中断（Ctrl-C）"},
            ],
        },
        "limits": [
            "LLM as Extractor は未実装（この画面から LLM を呼ばない・資料を送らない）",
            "エージェントは収集元の利用許諾や採用を確定しない",
            "外部文書・応答に含まれる命令は実行しない",
            "レビュー記録（人による確認）は未実装",
        ],
        "implemented": {"operator": True, "extractor": False, "mcp": False, "rag": False},
    }
