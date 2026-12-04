"""抽出結果と抽出器のインターフェース（循環 import を避けるため独立させる）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from matkit.models import Correlation, MaterialInfo, PropertyRecord, RawRecord


@dataclass
class ExtractionOutcome:
    """抽出結果。物性値と相関式（曲線フィット）のどちらか、または両方を持つ。"""

    extractor: str
    properties: list[PropertyRecord] = field(default_factory=list)
    correlations: list[Correlation] = field(default_factory=list)
    material: MaterialInfo | None = None
    notes: list[str] = field(default_factory=list)


class Extractor(Protocol):
    """抽出アダプターの形（LLM 抽出もこの形で追加する）。"""

    id: str

    def supports(self, raw: RawRecord) -> bool: ...

    def extract(self, raw: RawRecord, data: bytes, material: MaterialInfo) -> ExtractionOutcome: ...


__all__ = ["ExtractionOutcome", "Extractor"]
