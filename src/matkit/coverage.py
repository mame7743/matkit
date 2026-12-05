"""Coverage（要求に対する充足判定）。

`docs/09` の状態機械を、現在の証拠の種類に合わせて実装する。

**到達できる最大状態は `acquired_unverified`。** `verified` は「機械検査がエラーなし」に
加えて原本照合の記録を必要とし、`accepted` は用途別の人の採用記録を必要とする。
どちらの記録もまだ保存できないため、ここでは昇格させない（`check` の成功やエラー 0 件を
採用・検証済みと読み替えない）。

判定は読み取り専用。ネットワークにも書き込まない。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from matkit.errors import DataError
from matkit.models import (
    Condition,
    MaterialDocument,
    PropertyRecord,
    Quantity,
    Strict,
    utc_now,
)
from matkit.profiles import PROFILE_SCHEMA_VERSION, Requirement, StudyProfile
from matkit.review import (
    AdoptionDecision,
    SourceVerification,
    list_decisions,
    list_verifications,
    record_fingerprint,
)
from matkit.units import TemperatureError, format_kelvin, to_kelvin
from matkit.workspace import DocumentEntry, Workspace, validation_message

COVERAGE_VERSION = "0.1.0-draft"

CoverageState = Literal["missing", "candidate", "acquired_unverified", "verified", "accepted"]
AxisFit = Literal["match", "mismatch", "unknown", "not_required"]
ValueBasisOfRecord = Literal["measured", "calculated"]

#: 要求の条件名として扱う軸（これ以外の条件は「要求に無い条件」として候補に列挙する）。
_CONDITION_AXIS = "conditions"
#: `applicability` のうち、条件ではない内部情報。
_APPLICABILITY_INTERNAL = {
    "basis",
    "correlation_id",
    "data_range",
    "curve_fit_error_percent",
}
#: 文書側の条件名のうち、温度として別扱いするもの・出典メモとして扱うもの。
_TEMPERATURE_NAMES = {"temperature", "temp", "t"}
_NOTE_CONDITION_NAMES = {"reference", "note", "notes"}

_LIMITATIONS = [
    "verified には人が原本と照合した記録、accepted には用途・理由・権利根拠のある採用記録が要る",
    "値種別は derivation の有無だけで判定する（measured と表示しても由来の確認を意味しない）",
    "要求に無い条件（RRR・熱処理など）は絞り込みに使わず、候補ごとに列挙する",
    "Coverage は要求に適合し得るかを示すもので、外部提供・再配布の可否ではない",
    "内容指紋かプロファイル版が変わると、以前の照合・採用は失効する（review_stale）",
]


class CoverageReason(Strict):
    """判定の理由。`code` は機械可読、`detail` は人が読む説明。"""

    code: str
    detail: str


class CoverageCandidate(Strict):
    """1 つの観測候補。要求の軸ごとの一致と、判定に使えなかった理由を持つ。"""

    record_id: str
    document_id: str
    document_path: str
    property: str | None = None
    name_raw: str
    qualifier: str
    value_raw: str
    normalized_value: str | None = None
    value_basis: ValueBasisOfRecord
    basis_evidence: Literal["derivation", "assumption"]
    temperature_k: str | None = None
    axes: dict[str, AxisFit]
    fit: AxisFit
    unrequested_conditions: list[str]
    #: 検査記録があるか（`check` 未実施と「エラー 0 件」を区別する）
    checked: bool
    issues: list[str]
    errors: int
    warnings: int
    #: 原本照合の記録（内容指紋が一致する `matches` があるか）
    source_verified: bool = False
    verification_method: str | None = None
    #: 用途別採用の記録（このプロファイル・版に有効なもの）
    adopted: bool = False
    adoption: str | None = None
    adoption_purpose: str | None = None
    rights_basis: str | None = None
    #: 記録はあるが内容指紋かプロファイル版が変わり失効した
    review_stale: bool = False
    reasons: list[CoverageReason]


class CoverageItem(Strict):
    """1 要求分の Coverage。"""

    property: str
    temperature: dict[str, Any]
    conditions: dict[str, str]
    allowed_value_basis: list[str]
    state: CoverageState
    reasons: list[CoverageReason]
    candidates: list[CoverageCandidate]
    counts: dict[str, int]


class CoverageReport(Strict):
    """1 プロファイル分の Coverage。"""

    schema_version: str = COVERAGE_VERSION
    profile_id: str
    revision: int
    generated_at: datetime
    material: dict[str, Any]
    store_root: str
    items: list[CoverageItem]
    summary: dict[str, int]
    excluded_documents: list[dict[str, str]]
    missing_properties: list[str]
    limitations: list[str]


def build_coverage(
    workspace: Workspace,
    profile: dict[str, Any] | StudyProfile,
    *,
    properties: list[str] | None = None,
) -> CoverageReport:
    """要求プロファイルと保存済み文書から Coverage を算定する（読み取り専用）。"""
    parsed = _parse_profile(profile)
    entries: list[DocumentEntry] = [e for e in workspace.documents() if e.document is not None]
    matched, excluded = _partition(entries, parsed.material.key)

    settings = workspace.settings
    verifications = list_verifications(settings)
    decisions = list_decisions(settings)

    selected = _selected_requirements(parsed.requirements, properties)
    items = [
        _evaluate_requirement(
            requirement,
            material=parsed.material,
            entries=matched,
            all_entry_count=len(entries),
            profile=parsed,
            verifications=verifications,
            decisions=decisions,
        )
        for requirement in selected
    ]
    return CoverageReport(
        profile_id=parsed.profile_id,
        revision=parsed.revision,
        generated_at=utc_now(),
        material=parsed.material.model_dump(mode="json"),
        store_root=str(workspace.settings.store_root),
        items=items,
        summary=_summary(items),
        excluded_documents=excluded,
        missing_properties=_missing_properties(parsed.requirements),
        limitations=list(_LIMITATIONS),
    )


# --- プロファイル ---


def _parse_profile(profile: dict[str, Any] | StudyProfile) -> StudyProfile:
    if isinstance(profile, StudyProfile):
        return profile
    if not isinstance(profile, dict):  # pragma: no cover - 呼び出し側の型エラー
        raise DataError("profile must be a dict or StudyProfile")
    if profile.get("unreadable"):
        raise DataError(f"profile を読めない: {profile.get('profile_id')!r}")
    try:
        return StudyProfile.model_validate(profile)
    except ValueError as exc:
        identifier = profile.get("profile_id") or "(unknown)"
        raise DataError(
            f"profile {identifier} が不正: {validation_message(exc)}",
            hint="`matkit profile` で保存し直す（草案スキーマ: " + PROFILE_SCHEMA_VERSION + "）",
        ) from exc


def _selected_requirements(
    requirements: list[Requirement], properties: list[str] | None
) -> list[Requirement]:
    if not properties:
        return list(requirements)
    wanted = {item.strip() for item in properties if item.strip()}
    return [item for item in requirements if item.property in wanted]


def _missing_properties(requirements: list[Requirement]) -> list[str]:
    """要求に無い主要物性（Coverage の対象外であることを明示する）。"""
    from matkit.inventory import REQUIRED_PROPERTIES

    requested = {item.property for item in requirements}
    return [prop for prop in REQUIRED_PROPERTIES if prop not in requested]


# --- 文書の選別 ---


def _partition(
    entries: list[DocumentEntry], material_key: str | None
) -> tuple[list[DocumentEntry], list[dict[str, str]]]:
    if not material_key:
        return entries, []
    matched: list[DocumentEntry] = []
    excluded: list[dict[str, str]] = []
    for entry in entries:
        document = entry.document
        assert document is not None  # 呼び出し側で絞っている
        document_key = document.material.key
        if document_key == material_key:
            matched.append(entry)
            continue
        excluded.append(
            {
                "document_id": entry.id,
                "path": str(entry.path),
                "material_key": document_key or "",
                "reason": "material_mismatch" if document_key else "material_unknown",
            }
        )
    return matched, excluded


# --- 要求 1 件の評価 ---


def _evaluate_requirement(
    requirement: Requirement,
    *,
    material: Any,
    entries: list[DocumentEntry],
    all_entry_count: int,
    profile: StudyProfile,
    verifications: list[SourceVerification],
    decisions: list[AdoptionDecision],
) -> CoverageItem:
    temperature = requirement.temperature
    bounds = _requirement_bounds(requirement)

    candidates: list[CoverageCandidate] = []
    for entry in entries:
        document = entry.document
        assert document is not None
        for record in document.properties:
            if record.property != requirement.property:
                continue
            candidates.append(
                _evaluate_candidate(
                    entry,
                    document,
                    record,
                    requirement=requirement,
                    material=material,
                    bounds=bounds,
                    profile=profile,
                    verifications=verifications,
                    decisions=decisions,
                )
            )

    state, reasons = _state_of(
        candidates,
        requirement=requirement,
        bounds=bounds,
        material=material,
        matched_documents=len(entries),
        all_documents=all_entry_count,
    )
    return CoverageItem(
        property=requirement.property,
        temperature=temperature.model_dump(mode="json"),
        conditions=dict(requirement.conditions),
        allowed_value_basis=list(requirement.allowed_value_basis),
        state=state,
        reasons=reasons,
        candidates=candidates,
        counts=_counts(candidates),
    )


def _requirement_bounds(
    requirement: Requirement,
) -> tuple[str, Any, Any]:
    """要求温度を K の有理数にする。単位が不正なら要求側の誤りとして失敗させる。"""
    temperature = requirement.temperature
    if temperature.kind == "none":
        return ("none", None, None)
    assert temperature.unit is not None  # モデル側で必須
    try:
        if temperature.kind == "point":
            value = to_kelvin(temperature.value or "", temperature.unit)
            return ("point", value, value)
        low = to_kelvin(temperature.low or "", temperature.unit)
        high = to_kelvin(temperature.high or "", temperature.unit)
    except TemperatureError as exc:
        raise DataError(
            f"{requirement.property} の要求温度が不正: {exc.message}",
            hint=exc.hint,
        ) from exc
    return ("range", low, high)


def _evaluate_candidate(
    entry: DocumentEntry,
    document: MaterialDocument,
    record: PropertyRecord,
    *,
    requirement: Requirement,
    material: Any,
    bounds: tuple[str, Any, Any],
    profile: StudyProfile,
    verifications: list[SourceVerification],
    decisions: list[AdoptionDecision],
) -> CoverageCandidate:
    reasons: list[CoverageReason] = []
    axes: dict[str, AxisFit] = {}

    axes["material"] = "match" if material.key else "unknown"
    if not material.key:
        reasons.append(
            CoverageReason(
                code="material_unknown",
                detail="プロファイルに材料キーが無いため、材料の一致を確認できない",
            )
        )

    for axis, required in (
        ("standard", material.standard),
        ("grade", material.grade),
        ("state", material.state),
    ):
        axes[axis], reason = _identity_axis(axis, required, getattr(document.material, axis, None))
        if reason is not None:
            reasons.append(reason)

    value_basis: ValueBasisOfRecord = "calculated" if record.derivation else "measured"
    basis_evidence: Literal["derivation", "assumption"] = (
        "derivation" if record.derivation else "assumption"
    )
    allowed = list(requirement.allowed_value_basis)
    if value_basis in allowed:
        axes["value_basis"] = "match"
    else:
        axes["value_basis"] = "mismatch"
        reasons.append(
            CoverageReason(
                code="basis_mismatch",
                detail=f"要求 {', '.join(allowed)} に対して {value_basis}",
            )
        )
    if basis_evidence == "assumption":
        reasons.append(
            CoverageReason(
                code="basis_unverified",
                detail="導出記録が無いため measured とした（由来は原本で確認する）",
            )
        )

    temperature_k, temperature_axis, temperature_reason = _temperature_axis(record, bounds)
    axes["temperature"] = temperature_axis
    if temperature_reason is not None:
        reasons.append(temperature_reason)
    if temperature_axis == "match" and bounds[0] == "range":
        reasons.append(
            CoverageReason(
                code="point_for_range",
                detail="範囲要求に対して 1 点の値（範囲全体の充足とはみなさない）",
            )
        )

    record_conditions = _record_conditions(record)
    requested = {name: value for name, value in requirement.conditions.items()}
    unrequested: list[str] = []
    for name, required_value in requested.items():
        actual = record_conditions.get(name)
        axis_name = f"{_CONDITION_AXIS}.{name}"
        if actual is None:
            axes[axis_name] = "unknown"
            reasons.append(
                CoverageReason(
                    code="condition_unknown",
                    detail=f"要求条件 {name}={required_value} が値側に無い",
                )
            )
        elif _normalize_condition(actual) == _normalize_condition(required_value):
            axes[axis_name] = "match"
        else:
            axes[axis_name] = "mismatch"
            reasons.append(
                CoverageReason(
                    code="condition_mismatch",
                    detail=f"要求条件 {name}={required_value} に対して {actual}",
                )
            )
    for name, value in record_conditions.items():
        if name in requested or name in _TEMPERATURE_NAMES or name in _NOTE_CONDITION_NAMES:
            continue
        unrequested.append(f"{name}={value}")
    for name in record.applicability:
        key = name.lower()
        if key in _APPLICABILITY_INTERNAL or key in requested or key in _TEMPERATURE_NAMES:
            continue
        text = f"{key}={record.applicability[name]}"
        if text not in unrequested:
            unrequested.append(text)
    if unrequested:
        reasons.append(
            CoverageReason(
                code="condition_unrequested",
                detail="要求に無い条件を持つ値: " + ", ".join(sorted(unrequested)),
            )
        )

    issues, errors, warnings = _validation_state(record)
    verification = _verification_of(record, verifications)
    decision, stale = _decision_of(
        record,
        decisions,
        profile_id=profile.profile_id,
        profile_revision=profile.revision,
    )
    if record.normalized is None:
        if record.normalization_error is not None:
            reasons.append(
                CoverageReason(
                    code="normalization_error",
                    detail=f"正規化エラー: {record.normalization_error.code}",
                )
            )
        else:
            reasons.append(CoverageReason(code="unnormalized", detail="unit による正規化が未実施"))

    return CoverageCandidate(
        record_id=record.id,
        document_id=entry.id,
        document_path=str(entry.path),
        property=record.property,
        name_raw=record.name_raw,
        qualifier=record.value.qualifier,
        value_raw=_value_text(record.value),
        normalized_value=_normalized_text(record),
        value_basis=value_basis,
        basis_evidence=basis_evidence,
        temperature_k=temperature_k,
        axes=axes,
        fit=_fit(axes),
        unrequested_conditions=sorted(unrequested),
        checked=record.validation is not None,
        issues=issues,
        errors=errors,
        warnings=warnings,
        source_verified=verification is not None,
        verification_method=(verification.method if verification is not None else None),
        adopted=decision is not None and decision.decision == "adopt",
        adoption=decision.decision if decision is not None else None,
        adoption_purpose=decision.purpose if decision is not None else None,
        rights_basis=decision.rights_basis if decision is not None else None,
        review_stale=stale,
        reasons=reasons,
    )


def _identity_axis(axis: str, required: str | None, actual: str | None) -> tuple[AxisFit, Any]:
    if not required:
        return "not_required", None
    if not actual:
        return "unknown", CoverageReason(
            code=f"{axis}_unknown", detail=f"要求 {axis}={required} に対して値側に記載が無い"
        )
    if _normalize_condition(required) == _normalize_condition(actual):
        return "match", None
    return "mismatch", CoverageReason(
        code=f"{axis}_mismatch", detail=f"要求 {axis}={required} に対して {actual}"
    )


def _temperature_axis(
    record: PropertyRecord, bounds: tuple[str, Any, Any]
) -> tuple[str | None, AxisFit, CoverageReason | None]:
    kind, low, high = bounds
    if kind == "none":
        return None, "not_required", None

    record_low, record_high = _record_temperature_range(record)
    if record_low is None:
        return (
            None,
            "unknown",
            CoverageReason(
                code="condition_unknown", detail="値に温度が無い（温度の条件を確認できない）"
            ),
        )
    text = (
        format_kelvin(record_low)
        if record_high is None or record_high == record_low
        else f"{format_kelvin(record_low)}–{format_kelvin(record_high)}"
    )
    if kind == "point":
        fits = record_high is None or record_high == record_low
        inside = fits and record_low == low
    else:
        record_top = record_low if record_high is None else record_high
        inside = low <= record_low and record_top <= high
        partial = not inside and low <= record_top and record_low <= high
        if partial:
            return (
                text,
                "unknown",
                CoverageReason(
                    code="temperature_partial",
                    detail=(
                        f"値の温度 {text} K が要求範囲 {format_kelvin(low)}–"
                        f"{format_kelvin(high)} K の一部にしか重ならない"
                    ),
                ),
            )
    if inside:
        return text, "match", None
    return (
        text,
        "mismatch",
        CoverageReason(
            code="temperature_mismatch",
            detail=f"値の温度 {text} K が要求と一致しない",
        ),
    )


def _record_temperature_range(record: PropertyRecord) -> tuple[Any, Any]:
    """値の温度（K）。導出値は `derivation.temperature_k` を優先する。"""
    if record.derivation is not None and record.derivation.temperature_k:
        try:
            return to_kelvin(record.derivation.temperature_k, "K"), None
        except TemperatureError:
            return None, None
    for condition in record.conditions:
        if condition.name.strip().lower() not in _TEMPERATURE_NAMES:
            continue
        quantity = condition.quantity
        if quantity is None or not quantity.values:
            continue
        unit = quantity.unit or quantity.unit_raw
        if not unit:
            continue
        try:
            values = [to_kelvin(value, unit) for value in quantity.values]
        except TemperatureError:
            continue
        if len(values) == 1:
            return values[0], None
        return values[0], values[1]
    return None, None


def _record_conditions(record: PropertyRecord) -> dict[str, str]:
    result: dict[str, str] = {}
    for condition in record.conditions:
        name = condition.name.strip().lower()
        if name in _TEMPERATURE_NAMES or name in _NOTE_CONDITION_NAMES:
            continue
        text = _condition_text(condition)
        if text:
            result[name] = text
    for name, value in record.applicability.items():
        key = name.lower()
        if key in _APPLICABILITY_INTERNAL or key in result:
            continue
        result[key] = str(value)
    return result


def _condition_text(condition: Condition) -> str:
    if condition.quantity is not None and condition.quantity.values:
        quantity = condition.quantity
        unit = quantity.unit or quantity.unit_raw or ""
        return f"{_join_values(quantity)} {unit}".strip()
    return (condition.text or "").strip()


def _normalize_condition(text: str) -> str:
    return "".join(str(text).split()).casefold()


# --- 状態の決定 ---


def _verification_of(
    record: PropertyRecord, verifications: list[SourceVerification]
) -> SourceVerification | None:
    """内容指紋が一致する最新の照合（`matches` のときだけ返す）。"""
    fingerprint = record_fingerprint(record)
    for item in reversed(verifications):
        if item.record_id != record.id or item.record_fingerprint != fingerprint:
            continue
        return item if item.outcome == "matches" else None
    return None


def _decision_of(
    record: PropertyRecord,
    decisions: list[AdoptionDecision],
    *,
    profile_id: str,
    profile_revision: int,
) -> tuple[AdoptionDecision | None, bool]:
    """このプロファイル・版に有効な最新の採否と、失効の有無。"""
    fingerprint = record_fingerprint(record)
    stale = False
    for item in reversed(decisions):
        if item.record_id != record.id or item.profile_id != profile_id:
            continue
        if item.record_fingerprint != fingerprint or item.profile_revision != profile_revision:
            stale = True
            continue
        return item, stale
    return None, stale


def _state_of(
    candidates: list[CoverageCandidate],
    *,
    requirement: Requirement,
    bounds: tuple[str, Any, Any],
    material: Any,
    matched_documents: int,
    all_documents: int,
) -> tuple[CoverageState, list[CoverageReason]]:
    if not candidates:
        detail = (
            "材料が一致する文書に、この物性の値が無い"
            if matched_documents
            else "材料が一致する文書が無い"
        )
        return "missing", [
            CoverageReason(code="missing_value", detail=detail),
            CoverageReason(
                code="scope",
                detail=f"対象文書 {matched_documents} 件 / 全 {all_documents} 件",
            ),
        ]

    reasons: list[CoverageReason] = []
    matched = [c for c in candidates if c.fit == "match"]
    if not matched:
        codes: dict[str, str] = {}
        for candidate in candidates:
            for reason in candidate.reasons:
                codes.setdefault(reason.code, reason.detail)
        for code, detail in codes.items():
            reasons.append(CoverageReason(code=code, detail=detail))
        return "candidate", reasons

    verified = [c for c in matched if c.source_verified and not c.errors]
    adopted = [c for c in verified if c.adopted]
    if adopted:
        purposes = sorted({c.adoption_purpose or "" for c in adopted if c.adoption_purpose})
        rights = sorted({c.rights_basis or "" for c in adopted if c.rights_basis})
        detail = "プロファイルの用途に採用済み"
        if purposes:
            detail += "（用途: " + ", ".join(purposes) + "）"
        if rights:
            detail += "（権利の根拠: " + ", ".join(rights) + "）"
        reasons = [CoverageReason(code="accepted", detail=detail)]
        if len(adopted) < len(matched):
            reasons.append(
                CoverageReason(
                    code="not_all_accepted",
                    detail=(
                        f"適合し得る値 {len(matched)} 件のうち採用は {len(adopted)} 件"
                        "（未採用の候補も残る）"
                    ),
                )
            )
        _append_common_reasons(reasons, matched, bounds, material)
        return "accepted", reasons

    if verified:
        reasons = [
            CoverageReason(
                code="source_verified",
                detail="原本照合の記録がある（機械検査のエラーも無い）",
            )
        ]
        _append_common_reasons(reasons, matched, bounds, material)
        if len(verified) < len(matched):
            reasons.append(
                CoverageReason(
                    code="not_all_verified",
                    detail=(f"適合し得る値 {len(matched)} 件のうち照合済みは {len(verified)} 件"),
                )
            )
        held = [c for c in verified if c.adoption in {"reject", "hold"}]
        if held:
            reasons.append(
                CoverageReason(
                    code="adoption_not_accepted",
                    detail=f"採用しない/保留の記録がある値が {len(held)} 件",
                )
            )
        return "verified", reasons

    reasons = []
    if any(c.source_verified for c in matched):
        reasons.append(
            CoverageReason(
                code="check_errors",
                detail="原本照合はあるが機械検査がエラーの値がある",
            )
        )
    else:
        reasons.append(
            CoverageReason(
                code="source_not_verified",
                detail="原本照合の記録が無い（verified には人が原本と照合した記録が必要）",
            )
        )
    _append_common_reasons(reasons, matched, bounds, material)
    return "acquired_unverified", reasons


def _append_common_reasons(
    reasons: list[CoverageReason],
    matched: list[CoverageCandidate],
    bounds: tuple[str, Any, Any],
    material: Any,
) -> None:
    if any(not c.checked for c in matched):
        reasons.append(
            CoverageReason(
                code="unchecked",
                detail="機械検査が未実施の値がある（`matkit check` を実行する）",
            )
        )
    errors = [c for c in matched if c.errors]
    if errors:
        reasons.append(
            CoverageReason(
                code="check_errors",
                detail=f"機械検査がエラーの値が {len(errors)} 件ある（検査結果を確認する）",
            )
        )
    if any(c.basis_evidence == "assumption" for c in matched):
        reasons.append(
            CoverageReason(
                code="basis_unverified",
                detail="measured とした値の由来が未確認（導出記録が無い）",
            )
        )
    if bounds[0] == "range" and all(c.axes.get("temperature") == "match" for c in matched):
        reasons.append(
            CoverageReason(
                code="range_partially_covered",
                detail="範囲要求を 1 点の値で満たしているだけ（範囲全体の充足ではない）",
            )
        )
    unrequested = {item for candidate in matched for item in candidate.unrequested_conditions}
    if unrequested:
        reasons.append(
            CoverageReason(
                code="condition_unrequested",
                detail="要求に無い条件を持つ値を含む: " + ", ".join(sorted(unrequested)),
            )
        )
    if not material.grade:
        reasons.append(
            CoverageReason(
                code="grade_not_required",
                detail="プロファイルにグレードの要求が無い（一般値を含み得る）",
            )
        )
    if any(c.review_stale for c in matched):
        reasons.append(
            CoverageReason(
                code="review_stale",
                detail="以前の確認・採用は無効（値・条件・出典かプロファイル版が変わった）",
            )
        )


def _counts(candidates: list[CoverageCandidate]) -> dict[str, int]:
    counts = {"total": len(candidates), "match": 0, "mismatch": 0, "unknown": 0}
    for candidate in candidates:
        counts[candidate.fit] = counts.get(candidate.fit, 0) + 1
        counts[f"basis.{candidate.value_basis}"] = (
            counts.get(f"basis.{candidate.value_basis}", 0) + 1
        )
        if candidate.errors:
            counts["with_errors"] = counts.get("with_errors", 0) + 1
        if candidate.warnings:
            counts["with_warnings"] = counts.get("with_warnings", 0) + 1
        if candidate.source_verified:
            counts["source_verified"] = counts.get("source_verified", 0) + 1
        if candidate.adopted:
            counts["adopted"] = counts.get("adopted", 0) + 1
    return counts


def _summary(items: list[CoverageItem]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for item in items:
        summary[item.state] = summary.get(item.state, 0) + 1
        for reason in item.reasons:
            summary[f"reason.{reason.code}"] = summary.get(f"reason.{reason.code}", 0) + 1
    summary["requirements"] = len(items)
    return summary


# --- 表示用の文字列 ---


def _fit(axes: dict[str, AxisFit]) -> AxisFit:
    values = [value for value in axes.values() if value != "not_required"]
    if not values:
        return "match"
    if "mismatch" in values:
        return "mismatch"
    if "unknown" in values:
        return "unknown"
    return "match"


def _validation_state(record: PropertyRecord) -> tuple[list[str], int, int]:
    if record.validation is None:
        return [], 0, 0
    issues = [issue.code for issue in record.validation.issues]
    return issues, len(record.validation.errors), len(record.validation.warnings)


def _join_values(quantity: Quantity) -> str:
    if len(quantity.values) > 1:
        return "–".join(quantity.values)
    return quantity.values[0] if quantity.values else ""


def _value_text(quantity: Quantity) -> str:
    prefix = {
        "exact": "",
        "gt": ">",
        "gte": "≥",
        "lt": "<",
        "lte": "≤",
        "approx": "~",
        "range": "",
    }.get(quantity.qualifier, "")
    unit = quantity.unit_raw or quantity.unit or ""
    return f"{prefix}{_join_values(quantity)} {unit}".strip()


def _normalized_text(record: PropertyRecord) -> str | None:
    normalized = record.normalized
    if normalized is None:
        return None
    return f"{_join_values(Quantity(values=normalized.values))} {normalized.unit}".strip()


__all__ = [
    "COVERAGE_VERSION",
    "CoverageCandidate",
    "CoverageItem",
    "CoverageReason",
    "CoverageReport",
    "build_coverage",
]
