"""調査プロファイル（要求条件）。

GUI の「調査設定」と `matkit coverage` / `matkit batch` で共有する草案形式。
この型は要求条件を保持し、要求への適合判定は `matkit.coverage` が行う。
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import Field, field_validator, model_validator

from matkit.models import Open, Strict

PROFILE_SCHEMA_VERSION = "0.1.0-draft"

TemperatureKind = Literal["none", "point", "range"]
ValueBasis = Literal["measured", "calculated", "estimated", "unknown"]

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_CONDITION_NAME = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}$")


class TemperatureRequirement(Strict):
    """要求温度。`kind` が `none` なら温度では絞り込まない（未指定）。"""

    kind: TemperatureKind = "none"
    value: str | None = None
    low: str | None = None
    high: str | None = None
    unit: str | None = None

    @field_validator("value", "low", "high")
    @classmethod
    def _decimal_text(cls, text: str | None, info) -> str | None:
        if text is None:
            return None
        try:
            Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"{info.field_name} は十進数（例: 20 / 77.35）で入れる") from exc
        return text

    @model_validator(mode="after")
    def _shape(self) -> TemperatureRequirement:
        if self.kind == "none":
            if any(v is not None for v in (self.value, self.low, self.high)):
                raise ValueError("温度を「指定しない」ときは値・下限・上限を入れない")
            return self
        if not self.unit:
            raise ValueError("温度の単位（°C / K）を入れる")
        if self.kind == "point":
            if self.value is None or self.low is not None or self.high is not None:
                raise ValueError("「点」では値だけを入れる（下限・上限は空欄）")
            return self
        if self.low is None or self.high is None or self.value is not None:
            raise ValueError("「範囲」では下限と上限だけを入れる（値は空欄）")
        if Decimal(self.low) > Decimal(self.high):
            raise ValueError("範囲の下限が上限を超えている")
        return self


class Requirement(Strict):
    """1 物性分の要求。`property` は `unit` の物性キーを想定する（検証は `unit` 側）。"""

    property: str
    temperature: TemperatureRequirement = Field(default_factory=TemperatureRequirement)
    allowed_value_basis: list[ValueBasis] = Field(default_factory=lambda: ["measured"])
    #: 物性キー以外の要求条件（例: `{"rrr": "100"}`）。適合性に影響する不明・不一致を
    #: Coverage が報告できるようにする。未指定の条件では絞り込まない。
    conditions: dict[str, str] = Field(default_factory=dict)
    note: str | None = None

    @field_validator("conditions")
    @classmethod
    def _conditions(cls, values: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for name, value in values.items():
            key = str(name).strip().lower()
            if not _CONDITION_NAME.match(key):
                raise ValueError(
                    f"条件名は英小文字・数字・アンダースコア（例: rrr / heat_treatment）: {name!r}"
                )
            text = str(value).strip()
            if not text:
                raise ValueError(f"条件 {key} の値が空")
            if key in cleaned:
                raise ValueError(f"条件 {key} が重複している")
            cleaned[key] = text
        return cleaned

    @field_validator("property")
    @classmethod
    def _property(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("物性キーを入れる")
        return value.strip()

    @field_validator("allowed_value_basis")
    @classmethod
    def _basis(cls, values: list[ValueBasis]) -> list[ValueBasis]:
        if not values:
            raise ValueError("許容する値種別を 1 つ以上選ぶ")
        if len(set(values)) != len(values):
            raise ValueError("許容する値種別が重複している")
        return values


class StudyMaterial(Open):
    """要求する材料。規格・グレードの等価判定はしない（記載どおりに保持）。"""

    key: str | None = None
    name: str | None = None
    standard: str | None = None
    grade: str | None = None
    state: str | None = None


class StudyProfile(Strict):
    """調査プロジェクトの要求プロファイル。版は `revision` で単調増加させる。"""

    schema_version: str = PROFILE_SCHEMA_VERSION
    profile_id: str
    revision: int = Field(default=1, ge=1)
    title: str | None = None
    material: StudyMaterial = Field(default_factory=StudyMaterial)
    requirements: list[Requirement] = Field(default_factory=list)

    @field_validator("profile_id")
    @classmethod
    def _profile_id(cls, value: str) -> str:
        if not _SLUG.match(value):
            raise ValueError("プロファイル ID は英小文字・数字・ハイフン（64 文字以内）")
        return value

    @field_validator("schema_version")
    @classmethod
    def _version(cls, value: str) -> str:
        if value != PROFILE_SCHEMA_VERSION:
            raise ValueError(
                f"未対応の schema_version: {value!r}（想定: {PROFILE_SCHEMA_VERSION!r}）"
            )
        return value

    @model_validator(mode="after")
    def _unique_requirements(self) -> StudyProfile:
        keys = [requirement.property for requirement in self.requirements]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        if duplicates:
            raise ValueError(f"同じ物性が重複している: {', '.join(duplicates)}")
        return self
