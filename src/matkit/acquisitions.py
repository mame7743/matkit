"""取得イベントの記録（原本の内容と取得の履歴を分ける）。

原本は内容アドレス（sha256）で 1 つにまとまる。同じバイト列を別の日・別の URL から
取得しても raw_id は同じになるため、`RawRecord` だけでは取得の履歴にならない。
ここでは取得のたびに 1 行を追記し、いつ・どこから・どの利用条件で得たかを残す。

内容の識別（raw_id）と取得の識別（`acquisition_id`）は別物。監査では両方を参照する。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from matkit.config import Settings
from matkit.errors import DataError
from matkit.models import License, RawRecord, Strict, utc_now
from matkit.store import atomic_write_text

ACQUISITION_VERSION = "0.1.0-draft"

AccessMethod = Literal["network", "local_file"]


class Acquisition(Strict):
    """1 回の取得。取得条件は後の取得で上書きしない。"""

    schema_version: str = ACQUISITION_VERSION
    kind: Literal["acquisition"] = "acquisition"
    acquisition_id: str
    raw_id: str
    sha256: str
    source_id: str
    source_label: str
    access_method: AccessMethod
    url: str | None = None
    record: str | None = None
    retrieved_at: datetime
    http_status: int | None = None
    byte_size: int
    content_type: str | None = None
    license: License
    robots_checked: bool = False
    robots_allowed: bool | None = None
    min_interval_s: float | None = None
    material_key: str | None = None
    notes: list[str] = []


def record_acquisition(
    settings: Settings, record: RawRecord, *, access_method: AccessMethod
) -> Acquisition:
    """取得を 1 件追記する。同一の取得（同時刻・同条件）は重複させない。"""
    payload: dict[str, Any] = {
        "raw_id": record.raw_id,
        "sha256": record.sha256,
        "source_id": record.source_id,
        "source_label": record.source_label,
        "access_method": access_method,
        "url": record.url,
        "record": record.record,
        "retrieved_at": record.retrieved_at.isoformat(),
        "http_status": record.http_status,
        "byte_size": record.byte_size,
        "content_type": record.content_type,
        "license": record.license.model_dump(mode="json"),
        "robots_checked": record.access.robots_checked,
        "robots_allowed": record.access.robots_allowed,
        "min_interval_s": record.access.min_interval_s,
        "material_key": record.material_key,
        "notes": list(record.notes),
    }
    acquisition_id = _new_id(payload)
    existing = list_acquisitions(settings, raw_id=record.raw_id)
    for item in existing:
        if item.acquisition_id == acquisition_id:
            return item
    acquisition = Acquisition(
        acquisition_id=acquisition_id,
        **payload,
    )
    _append(settings, acquisition)
    return acquisition


def list_acquisitions(settings: Settings, *, raw_id: str | None = None) -> list[Acquisition]:
    """保存済みの取得イベント（古い順）。"""
    directory = settings.store.acquisitions_dir
    if not directory.exists():
        return []
    paths = sorted(directory.glob("*.jsonl"))
    if raw_id:
        paths = [path for path in paths if path.stem == raw_id]
    items: list[Acquisition] = []
    for path in paths:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                items.append(Acquisition.model_validate(json.loads(line)))
            except (json.JSONDecodeError, ValueError) as exc:
                raise DataError(
                    f"{path} の {number} 行目が取得記録として読めない: {exc}",
                    hint="記録は追記のみ。壊れた行は退避し、内容を確認してから再取得する",
                ) from exc
    return items


def _append(settings: Settings, acquisition: Acquisition) -> None:
    path = settings.store.acquisitions_dir / f"{acquisition.raw_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    line = json.dumps(acquisition.model_dump(mode="json"), ensure_ascii=False)
    atomic_write_text(path, existing + line + "\n")


def _new_id(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "acq-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def acquisition_summary(settings: Settings, raw_id: str) -> dict[str, Any]:
    """1 原本の取得履歴の要約（同じ内容を何度も取得したかを確認する）。"""
    items = list_acquisitions(settings, raw_id=raw_id)
    return {
        "raw_id": raw_id,
        "count": len(items),
        "first": items[0].model_dump(mode="json") if items else None,
        "latest": items[-1].model_dump(mode="json") if items else None,
        "sources": sorted({item.source_id for item in items}),
        "checked_at": utc_now().isoformat(),
    }
