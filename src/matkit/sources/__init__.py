"""収集元アダプターの登録。"""

from __future__ import annotations

from matkit.config import Settings, adopted_source_ids, source_definitions, source_status
from matkit.errors import UsageError
from matkit.sources.base import (
    FetchedDocument,
    FetchOptions,
    SearchHit,
    Source,
    resolve_source_id,
)
from matkit.sources.file import LocalFileSource
from matkit.sources.generic_url import GenericUrlSource
from matkit.sources.nist_trc import NistTrcSource
from matkit.sources.wikipedia import WikipediaSource

_REGISTRY: dict[str, type[Source]] = {
    WikipediaSource.id: WikipediaSource,
    NistTrcSource.id: NistTrcSource,
    GenericUrlSource.id: GenericUrlSource,
    LocalFileSource.id: LocalFileSource,
}

__all__ = [
    "FetchedDocument",
    "FetchOptions",
    "SearchHit",
    "Source",
    "available_source_ids",
    "declared_sources",
    "get_source",
    "resolve_source_id",
    "source_block_reason",
]


def available_source_ids() -> list[str]:
    """実装済み（adopted）の収集元 ID。"""
    return sorted(set(_REGISTRY) & set(adopted_source_ids()))


def declared_sources() -> list[dict]:
    """宣言されている全収集元（実装済み・候補・不採用）。"""
    return [dict(definition) for _, definition in sorted(source_definitions().items())]


def source_block_reason(source_id: str) -> str | None:
    """採用していない収集元なら、その理由を返す。"""
    definition = source_definitions().get(source_id)
    if definition is None:
        return None
    status = source_status(definition)
    decision = definition.get("decision") or {}
    reasons = "; ".join(decision.get("reasons", []))
    if status == "rejected":
        return f"source {source_id!r} is not adopted: {reasons}"
    if status == "candidate":
        return f"source {source_id!r} is a candidate but not implemented yet: {reasons}"
    if source_id not in _REGISTRY:
        return f"source {source_id!r} is declared as adopted but has no adapter"
    return None


def get_source(source_id: str, settings: Settings) -> Source:
    try:
        factory = _REGISTRY[source_id]
    except KeyError as exc:
        blocked = source_block_reason(source_id)
        if blocked:
            raise UsageError(blocked, hint="`matkit sources` に判定理由と根拠を出す") from exc
        raise UsageError(
            f"unknown source: {source_id}",
            hint=f"利用可能な収集元: {', '.join(available_source_ids())}",
        ) from exc
    blocked = source_block_reason(source_id)
    if blocked:
        raise UsageError(blocked, hint="`matkit sources` に判定理由と根拠を出す")
    return factory(settings)


def all_sources(settings: Settings) -> list[Source]:
    return [factory(settings) for _, factory in sorted(_REGISTRY.items())]
