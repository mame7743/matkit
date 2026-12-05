"""観測 DB の検索（`matkit db`）と調査出力（`matkit export`）。

検索は「要求に使える値」を探すための読み取り専用の操作。既定は採用済みの値で、
条件・値種別・根拠を隠さない。曖昧な名前検索で別材料を同じものとして扱わない。

出力は調査成果物であり、公開・再配布の許可ではない。権利を確認できない値は
値を出さず、除外理由と参照だけを残す。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from matkit.config import Settings
from matkit.coverage import build_coverage, record_temperature_range
from matkit.errors import DataError, UsageError
from matkit.models import MaterialDocument, PropertyRecord, Strict, utc_now
from matkit.review import (
    AdoptionDecision,
    SourceVerification,
    list_decisions,
    list_verifications,
    record_fingerprint,
    resolve_decision,
    resolve_verification,
)
from matkit.units import TemperatureError, format_kelvin, to_kelvin
from matkit.workspace import Workspace

LIBRARY_VERSION = "0.1.0-draft"

LibraryState = Literal["all", "verified", "adopted"]

#: 値・抜粋を出力してよい再配布条件。
_EXPORTABLE = {"allowed", "allowed-with-attribution"}

_NOTES = [
    "検索結果は要求への適合判定ではない。条件・値種別・根拠を確認して使う",
    "既定はこのプロファイルで採用済みの値。`--state verified|all` で広げられる",
    "条件が不明な値は温度を指定した検索で除外される（充足とはみなさない）",
]


class ObservationRow(Strict):
    """1 観測の検索用の平坦化。出典と判断の状態を落とさない。"""

    record_id: str
    document_id: str
    document_path: str
    material_key: str | None = None
    material_name: str
    grade: str | None = None
    standard: str | None = None
    property: str | None = None
    qualifier: str
    value_raw: str
    values_normalized: list[str] | None = None
    unit: str | None = None
    value_basis: str
    basis_evidence: str
    temperature_k: str | None = None
    conditions: dict[str, str]
    checked: bool
    errors: int
    warnings: int
    source_verified: bool
    verification_method: str | None = None
    adoption: str | None = None
    adoption_profile: str | None = None
    adoption_revision: int | None = None
    adoption_purpose: str | None = None
    rights_basis: str | None = None
    review_stale: bool
    source_id: str
    raw_id: str
    url: str | None = None
    license_id: str
    redistribution: str
    locator_kind: str
    fingerprint: str


class LibraryResult(Strict):
    schema_version: str = LIBRARY_VERSION
    generated_at: datetime
    query: dict[str, Any]
    rows: list[ObservationRow]
    counts: dict[str, int]
    notes: list[str]


def query_observations(
    settings: Settings,
    *,
    material: str | None = None,
    grade: str | None = None,
    property_key: str | None = None,
    temperature: str | None = None,
    temperature_unit: str = "K",
    state: LibraryState = "all",
    profile_id: str | None = None,
) -> LibraryResult:
    """保存済みの観測を条件で絞る。ネットワークも書き込みもしない。"""
    if state not in {"all", "verified", "adopted"}:
        raise UsageError(f"unknown state: {state}", hint="all / verified / adopted")
    if state == "adopted" and not profile_id:
        raise UsageError(
            "採用済みの絞り込みには --profile が要る",
            hint="採用は用途（プロファイル）ごとに記録している",
        )
    target_k = _parse_temperature(temperature, temperature_unit)

    profile_revision: int | None = None
    if profile_id:
        payload = settings.store.get_profile(profile_id)
        if payload is None:
            raise DataError(
                f"profile not found: {profile_id}",
                hint="`matkit coverage` で利用できるプロファイルを確認する",
            )
        profile_revision = int(payload.get("revision", 1))

    workspace = Workspace(settings=settings, documents_paths=[])
    verifications = list_verifications(settings)
    decisions = list_decisions(settings)

    counts = {
        "scanned": 0,
        "matched": 0,
        "excluded_material": 0,
        "excluded_property": 0,
        "excluded_temperature": 0,
        "excluded_state": 0,
        "excluded_review_stale": 0,
    }
    rows: list[ObservationRow] = []
    for entry in workspace.documents():
        document = entry.document
        if document is None:
            continue
        if not _material_matches(document, material, grade):
            counts["scanned"] += 1
            counts["excluded_material"] += 1
            continue
        for record in document.properties:
            counts["scanned"] += 1
            if property_key and record.property != property_key:
                counts["excluded_property"] += 1
                continue
            if target_k is not None:
                low, high = record_temperature_range(record)
                if low is None or not _temperature_matches(target_k, low, high):
                    counts["excluded_temperature"] += 1
                    continue
            row = _row(entry, document, record, verifications, decisions, profile_id)
            if row.review_stale:
                counts["excluded_review_stale"] += 1
            if not _state_matches(row, state):
                counts["excluded_state"] += 1
                continue
            rows.append(row)
            counts["matched"] += 1

    rows.sort(key=lambda row: (row.material_key or "", row.property or "", row.record_id))
    return LibraryResult(
        generated_at=utc_now(),
        query={
            "material": material,
            "grade": grade,
            "property": property_key,
            "temperature": temperature,
            "temperature_unit": temperature_unit if temperature else None,
            "state": state,
            "profile": profile_id,
            "profile_revision": profile_revision,
        },
        rows=rows,
        counts=counts,
        notes=list(_NOTES),
    )


def _material_matches(document: MaterialDocument, material: str | None, grade: str | None) -> bool:
    if material:
        key = (document.material.key or "").casefold()
        name = (document.material.name or "").casefold()
        wanted = material.casefold()
        if wanted not in {key, name}:
            return False
    return not (grade and _normalize(document.material.grade) != _normalize(grade))


def _normalize(text: str | None) -> str:
    return "".join(str(text or "").split()).casefold()


def _parse_temperature(text: str | None, unit: str) -> Any:
    if not text:
        return None
    try:
        return to_kelvin(text, unit)
    except TemperatureError as exc:
        raise UsageError(f"temperature が不正: {exc.message}", hint=exc.hint) from exc


def _temperature_matches(target: Any, low: Any, high: Any) -> bool:
    top = low if high is None else high
    return low <= target <= top


def _state_matches(row: ObservationRow, state: LibraryState) -> bool:
    if state == "all":
        return True
    if state == "verified":
        return row.source_verified and row.checked and row.errors == 0 and not row.review_stale
    return row.adoption == "adopt" and not row.review_stale


def _row(
    entry: Any,
    document: MaterialDocument,
    record: PropertyRecord,
    verifications: list[SourceVerification],
    decisions: list[AdoptionDecision],
    profile_id: str | None,
) -> ObservationRow:
    fingerprint = record_fingerprint(record)
    verification = resolve_verification(record, verifications, fingerprint=fingerprint)
    decision: AdoptionDecision | None = None
    stale = False
    if profile_id:
        decision, stale = resolve_decision(
            record,
            decisions,
            profile_id=profile_id,
            profile_revision=_revision_of(decisions, profile_id, record),
            fingerprint=fingerprint,
        )
    else:
        # プロファイル未指定では、用途を問わず最新の採否を示す（profile を併記する）。
        decision, stale = _latest_decision(decisions, record, fingerprint)
    low, _high = record_temperature_range(record)
    return ObservationRow(
        record_id=record.id,
        document_id=entry.id,
        document_path=str(entry.path),
        material_key=document.material.key,
        material_name=document.material.name,
        grade=document.material.grade,
        standard=document.material.standard,
        property=record.property,
        qualifier=record.value.qualifier,
        value_raw=_value_text(record),
        values_normalized=(
            list(record.normalized.values) if record.normalized is not None else None
        ),
        unit=(record.normalized.unit if record.normalized is not None else record.value.unit),
        value_basis="calculated" if record.derivation else "measured",
        basis_evidence="derivation" if record.derivation else "assumption",
        temperature_k=format_kelvin(low) if low is not None else None,
        conditions=_conditions(record),
        checked=record.validation is not None,
        errors=len(record.validation.errors) if record.validation is not None else 0,
        warnings=len(record.validation.warnings) if record.validation is not None else 0,
        source_verified=verification is not None,
        verification_method=verification.method if verification is not None else None,
        adoption=decision.decision if decision is not None else None,
        adoption_profile=decision.profile_id if decision is not None else None,
        adoption_revision=decision.profile_revision if decision is not None else None,
        adoption_purpose=decision.purpose if decision is not None else None,
        rights_basis=decision.rights_basis if decision is not None else None,
        review_stale=stale,
        source_id=record.provenance.source_id,
        raw_id=record.provenance.raw_id,
        url=record.provenance.url,
        license_id=record.provenance.license.id,
        redistribution=record.provenance.license.redistribution,
        locator_kind=record.provenance.locator.kind,
        fingerprint=fingerprint,
    )


def _revision_of(decisions: list[AdoptionDecision], profile_id: str, record: PropertyRecord) -> int:
    """その観測・プロファイルの最新記録の版（記録が無ければ 0 で失効させる）。"""
    for item in reversed(decisions):
        if item.record_id == record.id and item.profile_id == profile_id:
            return item.profile_revision
    return 0


def _latest_decision(
    decisions: list[AdoptionDecision], record: PropertyRecord, fingerprint: str
) -> tuple[AdoptionDecision | None, bool]:
    """用途を問わず、内容指紋が一致する最新の採否（失効の有無つき）。"""
    stale = False
    for item in reversed(decisions):
        if item.record_id != record.id:
            continue
        if item.record_fingerprint != fingerprint:
            stale = True
            continue
        return item, stale
    return None, stale


def _value_text(record: PropertyRecord) -> str:
    quantity = record.value
    values = (
        "–".join(quantity.values)
        if len(quantity.values) > 1
        else (quantity.values[0] if quantity.values else "")
    )
    unit = quantity.unit_raw or quantity.unit or ""
    return f"{values} {unit}".strip()


def _conditions(record: PropertyRecord) -> dict[str, str]:
    result: dict[str, str] = {}
    for condition in record.conditions:
        if condition.quantity is not None and condition.quantity.values:
            unit = condition.quantity.unit or condition.quantity.unit_raw or ""
            result[condition.name] = " ".join(condition.quantity.values) + (f" {unit}".rstrip())
        elif condition.text:
            result[condition.name] = condition.text
    for name, value in record.applicability.items():
        result.setdefault(name.lower(), str(value))
    return result


# --- 調査出力 ---


class ExportEntry(Strict):
    """出力に含める観測。権利の都合で値を出さない場合は値が空になる。"""

    record_id: str
    property: str | None = None
    material_key: str | None = None
    value_raw: str | None = None
    normalized: dict[str, Any] | None = None
    conditions: dict[str, str]
    value_basis: str
    temperature_k: str | None = None
    source_id: str
    raw_id: str
    url: str | None = None
    license_id: str
    license_url: str | None = None
    attribution: str | None = None
    locator: dict[str, Any]
    verification: dict[str, Any] | None = None
    adoption: dict[str, Any] | None = None
    rights: dict[str, str]
    fingerprint: str


class ExportReport(Strict):
    schema_version: str = LIBRARY_VERSION
    kind: str = "investigation_report"
    generated_at: datetime
    profile: dict[str, Any]
    coverage: list[dict[str, Any]]
    observations: list[ExportEntry]
    excluded: list[dict[str, str]]
    shortfalls: list[dict[str, Any]]
    notes: list[str]


def build_export(
    settings: Settings,
    profile: dict[str, Any],
    *,
    properties: list[str] | None = None,
) -> ExportReport:
    """要求・Coverage・採用値・根拠・不足理由をまとめる（権利で値を絞る）。"""
    workspace = Workspace(settings=settings, documents_paths=[])
    report = build_coverage(workspace, profile, properties=properties)
    profile_id = report.profile_id
    revision = report.revision

    verifications = list_verifications(settings)
    decisions = list_decisions(settings)

    entries: list[ExportEntry] = []
    excluded: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in report.items:
        for candidate in item.candidates:
            if candidate.fit != "match" or candidate.record_id in seen:
                continue
            seen.add(candidate.record_id)
            found = _find_record(workspace, candidate.document_id, candidate.record_id)
            if found is None:  # pragma: no cover - Coverage と同時に読むので通常は起きない
                continue
            document, record = found
            fingerprint = record_fingerprint(record)
            verification = resolve_verification(record, verifications, fingerprint=fingerprint)
            decision, _ = resolve_decision(
                record,
                decisions,
                profile_id=profile_id,
                profile_revision=revision,
                fingerprint=fingerprint,
            )
            include_value = record.provenance.license.redistribution in _EXPORTABLE
            rights = {
                "value_included": "yes" if include_value else "no",
                "reason": (
                    "license permits redistribution"
                    if include_value
                    else "redistribution not confirmed; only the reference is exported"
                ),
            }
            if not include_value:
                excluded.append(
                    {
                        "record_id": record.id,
                        "reason": "rights_unconfirmed",
                        "license_id": record.provenance.license.id,
                    }
                )
            entries.append(
                ExportEntry(
                    record_id=record.id,
                    property=record.property,
                    material_key=document.material.key,
                    value_raw=_value_text(record) if include_value else None,
                    normalized=(
                        {
                            "values": list(record.normalized.values),
                            "unit": record.normalized.unit,
                            "target_unit": record.normalized.target_unit,
                            "qualifier": record.normalized.qualifier,
                        }
                        if include_value and record.normalized is not None
                        else None
                    ),
                    conditions=_conditions(record),
                    value_basis="calculated" if record.derivation else "measured",
                    temperature_k=candidate.temperature_k,
                    source_id=record.provenance.source_id,
                    raw_id=record.provenance.raw_id,
                    url=record.provenance.url,
                    license_id=record.provenance.license.id,
                    license_url=record.provenance.license.url,
                    attribution=record.provenance.license.attribution,
                    locator={
                        "kind": record.provenance.locator.kind,
                        "detail": record.provenance.locator.detail,
                        "excerpt": record.provenance.locator.excerpt,
                    },
                    verification=(
                        {
                            "verification_id": verification.verification_id,
                            "method": verification.method,
                            "actor": verification.actor,
                            "verified_at": verification.verified_at.isoformat(),
                        }
                        if verification is not None
                        else None
                    ),
                    adoption=(
                        {
                            "decision_id": decision.decision_id,
                            "decision": decision.decision,
                            "purpose": decision.purpose,
                            "reason": decision.reason,
                            "actor": decision.actor,
                            "decided_at": decision.decided_at.isoformat(),
                            "rights_basis": decision.rights_basis,
                        }
                        if decision is not None
                        else None
                    ),
                    rights=rights,
                    fingerprint=fingerprint,
                )
            )

    shortfalls = [
        {
            "property": item.property,
            "state": item.state,
            "reasons": [reason.model_dump(mode="json") for reason in item.reasons],
        }
        for item in report.items
        if item.state in {"missing", "candidate"} or not any(c.adopted for c in item.candidates)
    ]
    return ExportReport(
        generated_at=utc_now(),
        profile={
            "profile_id": report.profile_id,
            "revision": report.revision,
            "material": report.material,
            "requirements": [item.model_dump(mode="json") for item in report.items],
        },
        coverage=[item.model_dump(mode="json") for item in report.items],
        observations=entries,
        excluded=excluded,
        shortfalls=shortfalls,
        notes=[
            "調査結果であり、公開・再配布・商用利用の許可ではない",
            "採用の記録が無い値は shortfalls に残す（未採用と不足を混同しない）",
            "license が redistribution を許可していない値は値を出さず参照だけを残す",
            *report.limitations,
        ],
    )


def _find_record(
    workspace: Workspace, document_id: str, record_id: str
) -> tuple[MaterialDocument, PropertyRecord] | None:
    for entry in workspace.documents():
        if entry.id != document_id or entry.document is None:
            continue
        for record in entry.document.properties:
            if record.id == record_id:
                return entry.document, record
    return None


def export_markdown(report: ExportReport) -> str:
    """同じ内容を人が読める形にする（JSON と内容を変えない）。"""
    profile = report.profile
    material = ", ".join(
        f"{key}={value}"
        for key, value in (
            ("key", profile["material"].get("key")),
            ("standard", profile["material"].get("standard")),
            ("grade", profile["material"].get("grade")),
        )
        if value
    )
    lines = [
        f"# 調査結果: {profile['profile_id']} rev.{profile['revision']}",
        "",
        f"- 材料: {material or '(未指定)'}",
        f"- 生成: {report.generated_at}",
        "",
        "## 要求ごとの状態",
        "",
        "| 物性 | 状態 | 採用 | 理由 |",
        "| --- | --- | --- | --- |",
    ]
    for item in report.coverage:
        adopted = sum(1 for c in item["candidates"] if c["adopted"])
        reasons = "; ".join(f"{reason['code']}: {reason['detail']}" for reason in item["reasons"])
        lines.append(f"| {item['property']} | {item['state']} | {adopted} | {reasons or '-'} |")
    lines.extend(["", "## 値と根拠", ""])
    if not report.observations:
        lines.append("（要求に適合する値は無い）")
    for entry in report.observations:
        value = entry.value_raw or "（権利未確認のため値を出さない）"
        lines.append(f"### {entry.property} — {value}")
        normalized = (
            " / ".join(entry.normalized["values"]) + f" {entry.normalized['unit']}"
            if entry.normalized
            else "正規化なし"
        )
        lines.append(f"- 正規化: {normalized}")
        lines.append(f"- 値種別: {entry.value_basis}")
        if entry.temperature_k:
            lines.append(f"- 温度: {entry.temperature_k} K")
        if entry.conditions:
            lines.append(
                "- 条件: " + ", ".join(f"{k}={v}" for k, v in sorted(entry.conditions.items()))
            )
        lines.append(f"- 出典: {entry.source_id} {entry.url or ''} (license: {entry.license_id})")
        lines.append(
            f"- 原本: {entry.raw_id} 位置: {entry.locator['kind']}"
            f" {entry.locator.get('detail') or ''}".rstrip()
        )
        lines.append(
            "- 照合: "
            + (
                f"{entry.verification['method']} by {entry.verification['actor']}"
                if entry.verification
                else "無し"
            )
        )
        lines.append(
            "- 採用: "
            + (
                f"{entry.adoption['decision']}（用途: {entry.adoption['purpose']} / "
                f"{entry.adoption['reason']}）"
                if entry.adoption
                else "無し"
            )
        )
        lines.append(f"- 権利: {entry.rights['reason']}")
        lines.append("")
    if report.excluded:
        lines.extend(["## 値を出さなかった観測", ""])
        for item in report.excluded:
            lines.append(f"- {item['record_id']} ({item['reason']}, license={item['license_id']})")
        lines.append("")
    lines.extend(["## 不足・未採用", ""])
    if not report.shortfalls:
        lines.append("（無し）")
    for item in report.shortfalls:
        reasons = "; ".join(f"{r['code']}: {r['detail']}" for r in item["reasons"])
        lines.append(f"- {item['property']}: {item['state']} — {reasons}")
    lines.extend(["", "## 注記", ""])
    lines.extend(f"- {note}" for note in report.notes)
    return "\n".join(lines)
