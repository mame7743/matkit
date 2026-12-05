"""原本照合（source verification）と用途別採用（adoption decision）の記録。

追記のみの JSONL に保存し、元の文書は変更しない。記録は **観測の内容指紋** に結び付ける。
値・条件・正規化結果・出典が変われば指紋が変わり、以前の確認・採用は効力を失う
（「古い記録で充足扱いにしない」）。

用途別採用は、その要求プロファイルの `revision` にも結び付ける。要求が変われば
採用の根拠（何を満たしたか）も変わるため、版が違う記録は使わない。

どちらも人の明示操作としてのみ作れる。`check` の成功やエラー 0 件を確認・採用と
読み替えない。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from matkit.config import Settings
from matkit.errors import DataError
from matkit.models import PropertyRecord, Strict, utc_now
from matkit.store import atomic_write_text

REVIEW_SCHEMA_VERSION = "0.1.0-draft"

VerificationOutcome = Literal["matches", "partially_matches", "does_not_match"]
DecisionKind = Literal["adopt", "reject", "hold"]

_VERIFICATIONS = "verifications.jsonl"
_DECISIONS = "decisions.jsonl"

#: 指紋に含める項目。ここを変えると過去の記録が一斉に失効するので、版として扱う。
_FINGERPRINT_VERSION = 1


class SourceVerification(Strict):
    """値が原本の記載と一致することを人が（または決定的な照合が）記録したもの。"""

    schema_version: str = REVIEW_SCHEMA_VERSION
    kind: Literal["source_verification"] = "source_verification"
    verification_id: str
    record_id: str
    record_fingerprint: str
    document_id: str
    document_sha256: str | None = None
    method: Literal["human", "deterministic_quote_match"]
    actor: str
    verified_at: datetime
    outcome: VerificationOutcome
    notes: str | None = None


class AdoptionDecision(Strict):
    """対象プロファイル・用途に対する採否。値そのものは変更しない。"""

    schema_version: str = REVIEW_SCHEMA_VERSION
    kind: Literal["adoption_decision"] = "adoption_decision"
    decision_id: str
    record_id: str
    record_fingerprint: str
    profile_id: str
    profile_revision: int
    purpose: str
    decision: DecisionKind
    actor: str
    decided_at: datetime
    reason: str
    #: `adopt` のときは必須。利用・再配布の根拠（ライセンス名、確認番号など）。
    rights_basis: str | None = None
    notes: str | None = None


def record_fingerprint(record: PropertyRecord) -> str:
    """観測の中身から指紋を作る（出典の同一性と、値・条件・正規化結果を含む）。"""
    payload = {
        "version": _FINGERPRINT_VERSION,
        "property": record.property,
        "name_raw": record.name_raw,
        "value": {
            "qualifier": record.value.qualifier,
            "values": list(record.value.values),
            "unit": record.value.unit,
            "unit_raw": record.value.unit_raw,
        },
        "conditions": [
            {
                "name": condition.name,
                "quantity": (
                    None
                    if condition.quantity is None
                    else {
                        "qualifier": condition.quantity.qualifier,
                        "values": list(condition.quantity.values),
                        "unit": condition.quantity.unit,
                        "unit_raw": condition.quantity.unit_raw,
                    }
                ),
                "text": condition.text,
            }
            for condition in record.conditions
        ],
        "derivation": (
            None
            if record.derivation is None
            else {
                "kind": record.derivation.kind,
                "correlation_id": record.derivation.correlation_id,
                "form": record.derivation.form,
                "temperature_k": record.derivation.temperature_k,
                "coefficient_scale": record.derivation.coefficient_scale,
            }
        ),
        "normalized": (
            None
            if record.normalized is None
            else {
                "qualifier": record.normalized.qualifier,
                "values": list(record.normalized.values),
                "unit": record.normalized.unit,
                "target_unit": record.normalized.target_unit,
            }
        ),
        "provenance": {
            "raw_sha256": record.provenance.raw_sha256,
            "source_id": record.provenance.source_id,
            "url": record.provenance.url,
            "locator_kind": record.provenance.locator.kind,
            "locator_detail": record.provenance.locator.detail,
        },
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --- 読み書き ---


def _path(settings: Settings, name: str):
    return settings.store.reviews_dir / name


def _append(settings: Settings, name: str, payload: dict[str, Any]) -> None:
    path = _path(settings, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    atomic_write_text(path, existing + json.dumps(payload, ensure_ascii=False) + "\n")


def _read(settings: Settings, name: str) -> list[dict[str, Any]]:
    path = _path(settings, name)
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DataError(
                f"{path} の {number} 行目が JSON として読めない: {exc}",
                hint="記録は追記のみ。壊れた行は手で退避し、内容を確認してから追加する",
            ) from exc
        if not isinstance(payload, dict):
            raise DataError(f"{path} の {number} 行目が object ではない")
        records.append(payload)
    return records


def list_verifications(settings: Settings) -> list[SourceVerification]:
    return [SourceVerification.model_validate(item) for item in _read(settings, _VERIFICATIONS)]


def list_decisions(settings: Settings) -> list[AdoptionDecision]:
    return [AdoptionDecision.model_validate(item) for item in _read(settings, _DECISIONS)]


def find_record(
    settings: Settings, record_id: str, *, document_id: str | None = None
) -> tuple[Any, PropertyRecord]:
    """ストア内の文書から観測を 1 件探す（重複したら文書の指定を求める）。"""
    from matkit.workspace import Workspace

    workspace = Workspace(settings=settings, documents_paths=[])
    hits: list[tuple[Any, PropertyRecord]] = []
    for entry in workspace.documents():
        if entry.document is None:
            continue
        if document_id and entry.id != document_id:
            continue
        for record in entry.document.properties:
            if record.id == record_id:
                hits.append((entry, record))
    if not hits:
        raise DataError(
            f"record not found: {record_id}",
            hint="`matkit inspect DOC` で観測 ID を確認する",
        )
    if len(hits) > 1:
        paths = ", ".join(str(entry.path) for entry, _ in hits[:3])
        raise DataError(
            f"record id が複数の文書にある: {record_id} ({paths})",
            hint="--document に文書 ID を指定する（`matkit inspect --list-store` 参照）",
        )
    return hits[0]


def record_verification(
    settings: Settings,
    *,
    record_id: str,
    actor: str,
    outcome: VerificationOutcome,
    document_id: str | None = None,
    method: Literal["human", "deterministic_quote_match"] = "human",
    document_sha256: str | None = None,
    notes: str | None = None,
    record: PropertyRecord | None = None,
) -> SourceVerification:
    """原本照合の結果を 1 件追記する（元の文書は変更しない）。"""
    _require_text(actor, "actor")
    entry_id = document_id
    if record is None:
        entry, record = find_record(settings, record_id, document_id=document_id)
        entry_id = entry.id
        document_sha256 = entry.sha256
    else:
        if record.id != record_id:  # pragma: no cover - 呼び出し側の誤り
            raise DataError("record_id does not match the given record")
        entry, _ = find_record(settings, record_id, document_id=document_id)
        entry_id = entry.id
        document_sha256 = entry.sha256
    payload = {
        "record_id": record_id,
        "record_fingerprint": record_fingerprint(record),
        "document_id": entry_id,
        "document_sha256": document_sha256,
        "method": method,
        "actor": actor.strip(),
        "verified_at": utc_now().isoformat().replace("+00:00", "Z"),
        "outcome": outcome,
        "notes": notes,
    }
    verification = SourceVerification(
        verification_id=_new_id("ver", payload),
        schema_version=REVIEW_SCHEMA_VERSION,
        **payload,
    )
    _append(settings, _VERIFICATIONS, verification.model_dump(mode="json"))
    return verification


def record_decision(
    settings: Settings,
    *,
    record_id: str,
    profile_id: str,
    decision: DecisionKind,
    reason: str,
    actor: str,
    purpose: str | None = None,
    rights_basis: str | None = None,
    notes: str | None = None,
    record: PropertyRecord | None = None,
) -> AdoptionDecision:
    """用途別の採否を 1 件追記する。`adopt` は確認済みの観測にだけ許す。"""
    _require_text(actor, "actor")
    _require_text(reason, "reason")
    profile = settings.store.get_profile(profile_id)
    if profile is None:
        raise DataError(
            f"profile not found: {profile_id}",
            hint="採用は要求プロファイルに結び付ける。先にプロファイルを保存する",
        )
    revision = int(profile.get("revision", 1))
    if record is None:
        _, record = find_record(settings, record_id)
    elif record.id != record_id:  # pragma: no cover
        raise DataError("record_id does not match the given record")
    fingerprint = record_fingerprint(record)

    if decision == "adopt":
        _require_text(purpose or "", "purpose")
        _require_text(rights_basis or "", "rights_basis")
        verification = effective_verification(settings, record, fingerprint=fingerprint)
        if verification is None:
            raise DataError(
                "原本照合が済んでいない観測は採用できない",
                hint=(
                    "`matkit review verify RECORD_ID --document DOC --actor ... "
                    "--outcome matches` で照合を記録してから採用する"
                ),
            )

    payload = {
        "record_id": record_id,
        "record_fingerprint": fingerprint,
        "profile_id": profile_id,
        "profile_revision": revision,
        "purpose": (purpose or "").strip(),
        "decision": decision,
        "actor": actor.strip(),
        "decided_at": utc_now().isoformat().replace("+00:00", "Z"),
        "reason": reason.strip(),
        "rights_basis": rights_basis.strip() if rights_basis else None,
        "notes": notes,
    }
    adoption = AdoptionDecision(
        decision_id=_new_id("dec", payload),
        schema_version=REVIEW_SCHEMA_VERSION,
        **payload,
    )
    _append(settings, _DECISIONS, adoption.model_dump(mode="json"))
    return adoption


# --- 有効な記録の解決 ---


def effective_verification(
    settings: Settings,
    record: PropertyRecord,
    *,
    fingerprint: str | None = None,
    verifications: list[SourceVerification] | None = None,
) -> SourceVerification | None:
    """内容指紋が一致する最新の照合のうち、`matches` のもの。"""
    expected = fingerprint or record_fingerprint(record)
    items = verifications if verifications is not None else list_verifications(settings)
    for item in reversed(items):
        if item.record_id != record.id:
            continue
        if item.record_fingerprint != expected:
            continue
        return item if item.outcome == "matches" else None
    return None


def effective_decision(
    settings: Settings,
    record: PropertyRecord,
    *,
    profile_id: str,
    profile_revision: int,
    fingerprint: str | None = None,
    decisions: list[AdoptionDecision] | None = None,
) -> tuple[AdoptionDecision | None, bool]:
    """有効な最新の採否と、無効化された記録があったかを返す。

    戻り値の 2 番目は「この観測・プロファイルに記録はあるが、内容指紋かプロファイル版が
    変わって失効した」ことを示す。
    """
    expected = fingerprint or record_fingerprint(record)
    items = decisions if decisions is not None else list_decisions(settings)
    stale = False
    for item in reversed(items):
        if item.record_id != record.id or item.profile_id != profile_id:
            continue
        if item.record_fingerprint != expected or item.profile_revision != profile_revision:
            stale = True
            continue
        return item, stale
    return None, stale


def _new_id(prefix: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"{prefix}-{hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:16]}"


def _require_text(value: str, name: str) -> None:
    if not value or not value.strip():
        raise DataError(f"{name} は必須")


def review_summary(settings: Settings) -> dict[str, Any]:
    """記録の件数と保存先（人が現状を確認するための要約）。"""
    verifications = list_verifications(settings)
    decisions = list_decisions(settings)
    by_decision: dict[str, int] = {}
    for item in decisions:
        by_decision[item.decision] = by_decision.get(item.decision, 0) + 1
    return {
        "store_root": str(settings.store_root),
        "verifications": len(verifications),
        "decisions": len(decisions),
        "decisions_by_kind": by_decision,
        "paths": {
            "verifications": str(_path(settings, _VERIFICATIONS)),
            "decisions": str(_path(settings, _DECISIONS)),
        },
    }
