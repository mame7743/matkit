"""収集元アダプターの登録。"""

from __future__ import annotations

from matkit.config import Settings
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
    "get_source",
    "resolve_source_id",
]


def available_source_ids() -> list[str]:
    return sorted(_REGISTRY)


def get_source(source_id: str, settings: Settings) -> Source:
    try:
        factory = _REGISTRY[source_id]
    except KeyError as exc:
        raise UsageError(
            f"unknown source: {source_id}",
            hint=f"利用可能な収集元: {', '.join(available_source_ids())}",
        ) from exc
    return factory(settings)


def all_sources(settings: Settings) -> list[Source]:
    return [factory(settings) for _, factory in sorted(_REGISTRY.items())]
