"""共通データスキーマ（Pydantic モデル）。

Raw / Extracted / Normalized / Validated を区別し、すべてに出典・取得日時・
原本ハッシュ・抽出方法・抽出箇所を持たせる。数値は float に変換せず十進文字列で
保持する（`unit` の出力をそのまま往復させるため）。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "0.1.0"

#: 測定値の質。`unit normalize` の qualifier と同じ語彙を使う。
Qualifier = Literal["exact", "gt", "gte", "lt", "lte", "approx", "range"]
Severity = Literal["error", "warning", "info"]
Status = Literal["extracted", "normalized", "validated"]
Redistribution = Literal["allowed", "allowed-with-attribution", "restricted", "unknown"]
LocatorKind = Literal[
    "html-infobox-row",
    "html-table-cell",
    "csv-row",
    "json-pointer",
    "pdf-page",
    "filename",
    "manual",
]


def utc_now() -> datetime:
    """秒精度の UTC 時刻。テストで差し替えやすいよう 1 か所にまとめる。"""
    return datetime.now(UTC).replace(microsecond=0)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Open(BaseModel):
    """読み込み側で将来のフィールドを落とさないための緩い基底クラス。"""

    model_config = ConfigDict(extra="ignore")


class License(Open):
    """収集元のライセンス。不明な項目は推測せず unknown にする。"""

    id: str = "unknown"
    url: str | None = None
    attribution: str | None = None
    redistribution: Redistribution = "unknown"
    notes: str | None = None


class AccessPolicy(Open):
    """取得時のアクセス方針と、その実行結果。"""

    min_interval_s: float = 0.0
    user_agent: str = ""
    robots_checked: bool = False
    robots_allowed: bool | None = None
    robots_rule: str | None = None
    notes: list[str] = Field(default_factory=list)


class RawRequest(Open):
    method: str = "GET"
    url: str | None = None
    user_agent: str = ""
    accept: str | None = None


class RawRecord(Open):
    """Raw: 取得した原本そのもののメタデータ。"""

    schema_version: str = SCHEMA_VERSION
    raw_id: str
    sha256: str
    path: str
    byte_size: int
    content_type: str | None = None
    source_id: str
    source_label: str
    record: str | None = None
    url: str | None = None
    retrieved_at: datetime
    http_status: int | None = None
    license: License = Field(default_factory=License)
    access: AccessPolicy = Field(default_factory=AccessPolicy)
    request: RawRequest = Field(default_factory=RawRequest)
    material_key: str | None = None
    material_hint: str | None = None
    notes: list[str] = Field(default_factory=list)


class Locator(Open):
    """抽出箇所。原本のどこから取ったかを機械可読に残す。"""

    kind: LocatorKind
    detail: dict[str, Any] = Field(default_factory=dict)
    excerpt: str | None = None


class Quantity(Open):
    """値と単位。`values` は十進文字列で、範囲なら 2 要素。"""

    qualifier: Qualifier = "exact"
    #: 数値として切り出せなかった場合は空。推測で埋めず、check が error にする。
    values: list[str] = Field(default_factory=list)
    unit: str | None = None
    unit_raw: str | None = None


class Condition(Open):
    """測定条件・適用条件。"""

    name: str
    quantity: Quantity | None = None
    text: str | None = None


class ToolInfo(Open):
    """外部ツール（`unit`）の同一性。バージョンではなく能力の指紋を残す。"""

    name: str = "unit"
    path: str = ""
    catalog_sha256: str | None = None
    properties_url: str | None = None


class NormalizedValue(Open):
    """Normalized: `unit` が変換した後の値。変換前は Quantity 側に残る。"""

    qualifier: Qualifier
    values: list[str]
    unit: str
    target_unit: str
    tool: ToolInfo = Field(default_factory=ToolInfo)
    request: dict[str, str] = Field(default_factory=dict)


class NormalizationError(Open):
    """`unit normalize` が拒否した理由（次元不一致・未知単位・構文など）。"""

    code: str
    message: str
    request: dict[str, str] = Field(default_factory=dict)


class Provenance(Open):
    """出典と抽出の来歴。1 物性値につき 1 つ必須。"""

    raw_id: str
    raw_sha256: str
    source_id: str
    url: str | None = None
    record: str | None = None
    retrieved_at: datetime
    license: License = Field(default_factory=License)
    extractor: str
    locator: Locator
    citation: str | None = None


class PropertyIssue(Open):
    severity: Severity
    code: str
    message: str
    field: str | None = None
    hint: str | None = None


class ValidationResult(Open):
    checked_at: datetime
    issues: list[PropertyIssue] = Field(default_factory=list)

    @property
    def errors(self) -> list[PropertyIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[PropertyIssue]:
        return [i for i in self.issues if i.severity == "warning"]


class PropertyRecord(Open):
    """1 つの物性値。抽出直後は status=extracted、正規化後に normalized が入る。"""

    id: str
    property: str | None = None
    name_raw: str
    value: Quantity
    raw_text: str
    conditions: list[Condition] = Field(default_factory=list)
    applicability: dict[str, str] = Field(default_factory=dict)
    status: Status = "extracted"
    normalized: NormalizedValue | None = None
    normalization_error: NormalizationError | None = None
    validation: ValidationResult | None = None
    provenance: Provenance
    notes: list[str] = Field(default_factory=list)

    def has_property_key(self) -> bool:
        return self.property is not None


class MaterialInfo(Open):
    name: str
    key: str | None = None
    aliases: list[str] = Field(default_factory=list)
    symbol: str | None = None
    grade: str | None = None
    standard: str | None = None
    uns: str | None = None
    form: str | None = None
    state: str | None = None
    notes: list[str] = Field(default_factory=list)


class RawReference(Open):
    """文書に埋め込む Raw への参照（store が無くても監査できるようにする）。"""

    raw_id: str
    sha256: str
    source_id: str
    url: str | None = None
    record: str | None = None
    retrieved_at: datetime
    license: License = Field(default_factory=License)


class Generator(Open):
    name: str = "matkit"
    version: str
    schema_version: str = SCHEMA_VERSION


class DocumentReport(Open):
    """Validated: 文書全体の検証結果。"""

    checked_at: datetime
    strict: bool = False
    errors: int = 0
    warnings: int = 0
    infos: int = 0
    issues: list[PropertyIssue] = Field(default_factory=list)


class MaterialDocument(Open):
    """Extracted / Normalized / Validated を通して流れる唯一の文書型。"""

    schema_version: str = SCHEMA_VERSION
    material: MaterialInfo
    properties: list[PropertyRecord] = Field(default_factory=list)
    raws: list[RawReference] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    generator: Generator
    report: DocumentReport | None = None
    notes: list[str] = Field(default_factory=list)

    def property_by_key(self, key: str) -> list[PropertyRecord]:
        return [p for p in self.properties if p.property == key]
