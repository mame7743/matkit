"""利用者が記録する収集元（ローカル記録）。

**この記録は取得を有効化しない。** CLI の `fetch --source` は同梱の
`src/matkit/data/sources.json`（＝調査と利用条件の確認結果）だけを見る。
GUI で URL・API・PDF・Excel の候補を書き留めても、matkit が勝手に取得したり、
利用許諾を得たことにはならない。正式な収集元にするには、根拠を確認して
`sources.json` とアダプターを追加する（`docs/05-sources.md` / `docs/08-source-registry.md`）。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator
from pydantic import ValidationError as PydanticValidationError

from matkit.models import Strict, utc_now

LOCAL_SOURCES_SCHEMA_VERSION = "0.1.0-draft"

LocalSourceKind = Literal["url", "html", "api", "pdf", "excel", "csv", "file", "other"]
LocalSourceStatus = Literal["candidate", "deferred", "rejected"]

_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class LocalSourceRecord(Strict):
    """利用者が記録した収集元の候補。利用許諾・取得可否は含めない。"""

    schema_version: str = LOCAL_SOURCES_SCHEMA_VERSION
    id: str
    name: str
    kind: LocalSourceKind = "url"
    url: str | None = None
    license: str | None = None
    status: LocalSourceStatus = "candidate"
    notes: list[str] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not _SLUG.match(value):
            raise ValueError(
                "ID は英小文字・数字・ピリオド・アンダースコア・ハイフン（64 文字以内）"
            )
        return value

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("名称を入れる")
        return value

    @field_validator("url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not value.startswith(("http://", "https://")):
            raise ValueError("URL は http:// か https:// で始める（不要なら空欄）")
        return value

    @field_validator("schema_version")
    @classmethod
    def _version(cls, value: str) -> str:
        if value != LOCAL_SOURCES_SCHEMA_VERSION:
            raise ValueError(f"未対応の schema_version: {value!r}")
        return value

    @field_validator("notes")
    @classmethod
    def _notes(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value and value.strip()]
        if len(cleaned) > 20:
            raise ValueError("メモは 20 件まで")
        return cleaned


class LocalSourceFile(Strict):
    """`sources.local.json` の全体。"""

    schema_version: str = LOCAL_SOURCES_SCHEMA_VERSION
    sources: list[LocalSourceRecord] = Field(default_factory=list)

    @field_validator("schema_version")
    @classmethod
    def _version(cls, value: str) -> str:
        if value != LOCAL_SOURCES_SCHEMA_VERSION:
            raise ValueError(f"未対応の schema_version: {value!r}")
        return value

    @field_validator("sources")
    @classmethod
    def _unique_ids(cls, values: list[LocalSourceRecord]) -> list[LocalSourceRecord]:
        ids = [item.id for item in values]
        if len(set(ids)) != len(ids):
            raise ValueError("同じ ID の記録が重複している")
        return sorted(values, key=lambda item: item.id)


def validate_record(payload: object) -> LocalSourceRecord:
    """1 件を検証する。失敗は `ValueError`（理由はそのまま返す）。"""
    try:
        return LocalSourceRecord.model_validate(payload)
    except PydanticValidationError as exc:
        raise ValueError(str(exc)) from None
