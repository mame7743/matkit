"""収集元アダプターの共通インターフェース。

新しい収集元は `Source` を実装して登録する。アダプターは「取得」だけを担当し、
抽出は `matkit.extract` に任せる。利用条件・ライセンス・アクセス方針は
`src/matkit/data/sources.json` に宣言し、取得結果のメタデータへ複写する。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from matkit.config import (
    Settings,
    material_links,
    resolve_material,
    source_definitions,
    source_status,
)
from matkit.errors import DataError, SourceError, UsageError
from matkit.models import AccessPolicy, License, RawRequest, utc_now


@dataclass(frozen=True)
class SearchHit:
    """`matkit search` の 1 件。Web 全文検索ではなく、宣言済みの収集先候補。"""

    source_id: str
    url: str
    material_key: str | None
    material_name: str | None
    record: str | None
    kind: str | None
    note: str | None
    license_id: str
    requires_network: bool
    verified: bool = False


@dataclass
class FetchedDocument:
    """取得結果。バイト列はそのまま原本として保存する。"""

    data: bytes
    url: str | None
    source_id: str
    source_label: str
    content_type: str | None
    retrieved_at: datetime
    license: License
    access: AccessPolicy
    request: RawRequest
    http_status: int | None = None
    record: str | None = None
    material_key: str | None = None
    material_hint: str | None = None
    notes: list[str] = field(default_factory=list)
    from_cache: bool = False


@dataclass
class FetchOptions:
    """取得時の上書き指定（利用者が明示した出典情報）。"""

    material: str | None = None
    url: str | None = None
    license_id: str | None = None
    license_url: str | None = None
    source_url: str | None = None
    label: str | None = None


class Source(ABC):
    """収集元アダプター。"""

    id = ""
    requires_network = False

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        definitions = source_definitions()
        if self.id not in definitions:
            raise DataError(f"source {self.id!r} is not declared in sources.json")
        self.definition: dict[str, Any] = definitions[self.id]

    # --- 宣言情報 ---
    @property
    def license(self) -> License:
        return License.model_validate(self.definition.get("license", {}))

    @property
    def label(self) -> str:
        return str(self.definition.get("name", self.id))

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": source_status(self.definition),
            "decision": self.definition.get("decision"),
            "requirements": self.definition.get("requirements"),
            "name": self.label,
            "kind": self.definition.get("kind"),
            "homepage": self.definition.get("homepage"),
            "requires_network": bool(self.definition.get("requires_network")),
            "coverage": self.definition.get("coverage"),
            "license": self.license.model_dump(mode="json"),
            "terms_url": self.definition.get("terms_url"),
            "access": self.definition.get("access", {}),
        }

    # --- 検索・取得 ---
    def search(self, query: str, *, limit: int = 20) -> list[SearchHit]:
        """既定実装はカタログ検索（宣言済みの材料と取得先だけを返す）。"""
        material = resolve_material(query)
        if material is None:
            return []
        hits: list[SearchHit] = []
        for link in material_links(material, self.id)[:limit]:
            hits.append(
                SearchHit(
                    source_id=self.id,
                    url=str(link.get("url", "")),
                    material_key=material.get("key"),
                    material_name=material.get("name"),
                    record=link.get("record"),
                    kind=link.get("kind"),
                    note=link.get("note"),
                    license_id=self.license.id,
                    requires_network=self.requires_network,
                    verified=bool(link.get("verified", False)),
                )
            )
        return hits

    @abstractmethod
    def fetch(self, options: FetchOptions) -> FetchedDocument:
        """材料名または URL から原本を取得する。"""

    # --- 補助 ---
    def resolve_link(self, options: FetchOptions) -> dict[str, Any]:
        if options.url:
            return {
                "source": self.id,
                "url": options.url,
                "record": None,
                "kind": None,
                "note": None,
            }
        if not options.material:
            raise UsageError(
                "fetch needs --material or --url",
                hint="例: matkit fetch --source wikipedia --material Cu",
            )
        material = resolve_material(options.material)
        if material is None:
            raise SourceError(
                f"material {options.material!r} is not in the catalog",
                hint="matkit search <name> で宣言済みの材料を確認する（推測で URL を作らない）",
            )
        links = material_links(material, self.id)
        if not links:
            known = ", ".join(
                sorted({link.get("source", "?") for link in material.get("links", [])})
            )
            raise SourceError(
                f"no {self.id} record is registered for {material.get('name')}",
                hint=f"登録済みの収集元: {known or 'なし'}",
            )
        link = dict(links[0])
        link["material_key"] = material.get("key")
        return link

    def material_hint(self, options: FetchOptions) -> str | None:
        if not options.material:
            return None
        material = resolve_material(options.material)
        return material.get("name") if material else options.material

    def access_policy(self) -> AccessPolicy:
        access = self.definition.get("access", {})
        return AccessPolicy(
            min_interval_s=float(access.get("min_interval_s", 0.0)),
            user_agent=self.settings.user_agent(str(access.get("user_agent", ""))),
            notes=list(access.get("notes", [])),
        )

    def effective_license(self, options: FetchOptions) -> License:
        """利用者が明示したライセンスを優先し、宣言値と食い違えば note に残す。"""
        base = self.license
        if not options.license_id:
            return base
        return License(
            id=options.license_id,
            url=options.license_url or base.url,
            attribution=base.attribution,
            redistribution=base.redistribution,
            notes=f"license overridden by the user (source declares {base.id})",
        )


def resolve_source_id(settings: Settings, *, source_id: str | None, url: str | None) -> str:
    """`--source` 未指定時に URL のホストから収集元を推定する。"""
    if source_id:
        return source_id
    if url:
        host = url.split("//", 1)[-1].split("/", 1)[0].lower()
        if host.endswith("wikipedia.org"):
            return "wikipedia"
        if host.endswith("trc.nist.gov"):
            return "nist_trc"
        path = Path(url)
        if url.startswith("file://") or "://" not in url or path.exists():
            return "file"
        return "url"
    raise UsageError(
        "--source is required",
        hint="matkit sources で利用可能な収集元を確認する",
    )


def local_now() -> datetime:
    return utc_now()
