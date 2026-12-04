"""設定・環境変数・同梱データ（カタログ・収集元定義・対応表）の読み込み。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from matkit.errors import DataError
from matkit.store import DEFAULT_STORE, Store, load_json


def data_dir() -> Path:
    """同梱データのディレクトリ。"""
    path = Path(__file__).resolve().parent / "data"
    if not path.is_dir():
        raise DataError(f"bundled data directory is missing: {path}")
    return path


@lru_cache(maxsize=8)
def _load_data_file(name: str) -> dict[str, Any]:
    path = data_dir() / name
    try:
        return load_json(path)
    except DataError as exc:
        raise DataError(f"bundled data file is broken: {path}") from exc


def load_catalog() -> dict[str, Any]:
    return _load_data_file("catalog.json")


def load_sources() -> dict[str, Any]:
    return _load_data_file("sources.json")


def load_property_aliases() -> dict[str, Any]:
    return _load_data_file("property_aliases.json")


def load_plausibility() -> dict[str, Any]:
    return _load_data_file("plausibility.json")


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    """実行時の設定。CLI フラグが環境変数より優先される。"""

    store_root: Path = DEFAULT_STORE
    offline: bool = False
    contact: str | None = None
    unit_binary: str | None = None
    timeout_s: float = 30.0
    #: どこから来た値か（UI の「適用元」表示用）。"default" / "環境変数" / "コマンドライン"
    store_origin: str = "既定値"
    offline_origin: str = "既定値"

    @classmethod
    def from_env(cls, **overrides: Any) -> Settings:
        settings = cls(
            store_root=Path(os.environ.get("MATKIT_STORE", str(DEFAULT_STORE))),
            offline=env_flag("MATKIT_OFFLINE"),
            contact=os.environ.get("MATKIT_CONTACT"),
            unit_binary=os.environ.get("MATKIT_UNIT"),
            store_origin="環境変数 MATKIT_STORE" if "MATKIT_STORE" in os.environ else "既定値",
            offline_origin=(
                "環境変数 MATKIT_OFFLINE" if "MATKIT_OFFLINE" in os.environ else "既定値"
            ),
        )
        for key, value in overrides.items():
            if value is not None:
                setattr(settings, key, value)
        return settings

    @property
    def store(self) -> Store:
        return Store(self.store_root)

    def user_agent(self, template: str) -> str:
        """収集元定義の UA テンプレートにバージョンと連絡先を埋める。"""
        from matkit import __version__

        agent = template.replace("{version}", __version__)
        if self.contact and self.contact not in agent:
            agent = f"{agent} contact:{self.contact}"
        return agent


def source_definitions() -> dict[str, dict[str, Any]]:
    """source_id -> 収集元定義（実装済み・候補・不採用のすべてを含む）。"""
    sources = load_sources().get("sources", [])
    return {source["id"]: source for source in sources}


def source_status(source: dict[str, Any]) -> str:
    """``adopted`` / ``candidate`` / ``rejected``。既定は adopted（後方互換）。"""
    return str(source.get("status", "adopted"))


def adopted_source_ids() -> list[str]:
    return sorted(
        source_id
        for source_id, source in source_definitions().items()
        if source_status(source) == "adopted"
    )


def catalog_materials() -> list[dict[str, Any]]:
    return list(load_catalog().get("materials", []))


def resolve_material(query: str) -> dict[str, Any] | None:
    """材料名・別名・キーからカタログ項目を引く。大文字小文字は無視する。"""
    needle = query.strip().lower()
    if not needle:
        return None
    for material in catalog_materials():
        names = {str(material.get("key", "")).lower(), str(material.get("name", "")).lower()}
        names.update(str(alias).lower() for alias in material.get("aliases", []))
        names.discard("")
        if needle in names:
            return material
    return None


def material_links(material: dict[str, Any], source_id: str | None = None) -> list[dict[str, Any]]:
    links = list(material.get("links", []))
    if source_id is None:
        return links
    return [link for link in links if link.get("source") == source_id]


def dump_bundled(name: str) -> str:
    """同梱データをそのまま返す（`matkit catalog` 用）。"""
    return json.dumps(_load_data_file(name), ensure_ascii=False, indent=2) + "\n"
