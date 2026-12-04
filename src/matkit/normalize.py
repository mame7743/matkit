"""正規化: 抽出した物性値を `unit` で保存単位へ変換する。

方針:
- 単位変換・次元検証・qualifier の解釈は `unit` に任せる（matkit は再実装しない）。
- 変換前の値（``PropertyRecord.value``）と変換後の値（``normalized``）を両方保持する。
- `unit` が拒否した場合は理由を ``normalization_error`` に残し、値を書き換えない。
- 物性キーが決まらない（property が null）ものは正規化しない。
"""

from __future__ import annotations

from matkit.errors import UsageError
from matkit.extract.quantity import measured_text
from matkit.models import (
    MaterialDocument,
    NormalizationError,
    NormalizedValue,
    PropertyRecord,
    utc_now,
)
from matkit.unit_cli import NormalizeRequest, UnitBridge


def _request_for(record: PropertyRecord, *, to_unit: str | None) -> NormalizeRequest | None:
    text = measured_text(record.value)
    if not text or not record.property:
        return None
    return NormalizeRequest(
        id=record.id,
        value=text,
        property=record.property,
        to_unit=to_unit,
    )


def normalize_document(
    document: MaterialDocument,
    bridge: UnitBridge,
    *,
    to_unit: str | None = None,
) -> MaterialDocument:
    """文書内の物性値をまとめて正規化する（1 回の `unit` 呼び出し）。"""
    tool = bridge.tool_info()
    requests: list[NormalizeRequest] = []
    for record in document.properties:
        request = _request_for(record, to_unit=to_unit)
        if request is not None:
            requests.append(request)

    outcomes = bridge.normalize_many(requests) if requests else {}

    for record in document.properties:
        request = _request_for(record, to_unit=to_unit)
        if request is None:
            record.normalized = None
            record.normalization_error = None
            if record.property:
                record.notes.append("not normalized: the value and unit could not be parsed")
            continue
        outcome = outcomes[request.id]
        if not outcome.ok:
            record.normalized = None
            record.normalization_error = NormalizationError(
                code=outcome.error_code or "error",
                message=outcome.error_message or "unit rejected the value",
                request=request.to_record(),
            )
            continue
        record.normalization_error = None
        record.normalized = NormalizedValue(
            qualifier=outcome.qualifier or "exact",  # type: ignore[arg-type]
            values=list(outcome.values),
            unit=outcome.unit or "",
            target_unit=to_unit or outcome.unit or "",
            tool=tool,
            request=request.to_record(),
        )
        record.status = "normalized"

    if to_unit and not requests:
        raise UsageError(
            f"no property could be normalized to {to_unit}",
            hint="物性キーが未対応か、値と単位を抽出できていない。`matkit inspect` で確認する。",
        )
    document.updated_at = utc_now()
    return document


def property_keys_needing_normalization(document: MaterialDocument) -> list[str]:
    return [p.id for p in document.properties if p.property and p.normalized is None]
