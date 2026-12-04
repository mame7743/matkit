"""検証（Check）: スキーマ・必須項目・物理次元・数値・工学的妥当性・出典・条件。

結果は error と warning を区別する。error は「データとして使えない」もの、
warning は「人が確認すべき」もの。`--strict` では warning も終了コードに反映する。
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from matkit.config import load_plausibility
from matkit.models import (
    Correlation,
    DocumentReport,
    MaterialDocument,
    PropertyIssue,
    PropertyRecord,
    ValidationResult,
    utc_now,
)

SUPPORTED_SCHEMA_VERSIONS = {"0.1.0", "0.2.0"}

_PLAUSIBILITY_UNKNOWN = object()


def check_document(
    document: MaterialDocument,
    property_table: dict[str, dict[str, str]],
    *,
    strict: bool = False,
) -> MaterialDocument:
    """文書を検証し、`report` と各物性値の `validation` を更新する。"""
    rules = load_plausibility()
    bounds: dict[str, dict[str, float]] = rules.get("bounds", {})
    temperature_dependent = set(rules.get("temperature_dependent", []))

    document_level: list[PropertyIssue] = []
    if document.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        document_level.append(
            PropertyIssue(
                severity="error",
                code="schema_version_unsupported",
                message=(
                    f"schema_version {document.schema_version!r} is not supported "
                    f"(supported: {', '.join(sorted(SUPPORTED_SCHEMA_VERSIONS))})"
                ),
                field="schema_version",
            )
        )
    if not document.material.name.strip():
        document_level.append(
            PropertyIssue(
                severity="error",
                code="material_name_missing",
                message="material.name is empty",
                field="material.name",
            )
        )
    if not document.properties and not document.correlations:
        document_level.append(
            PropertyIssue(
                severity="error",
                code="missing_property_records",
                message="the document has no property records and no correlations",
                hint="`matkit extract` の結果を確認する",
            )
        )

    if document.correlations and not document.properties:
        document_level.append(
            PropertyIssue(
                severity="info",
                code="correlations_only",
                message=(
                    f"the document holds {len(document.correlations)} correlations and no "
                    "property values yet"
                ),
                hint="`matkit evaluate <document> --temperature 300` で値を計算する",
            )
        )

    correlations = {correlation.id: correlation for correlation in document.correlations}
    all_issues: list[PropertyIssue] = list(document_level)
    for correlation in document.correlations:
        all_issues.extend(check_correlation(correlation, property_table))
    for record in document.properties:
        issues = check_property(record, property_table, bounds, temperature_dependent, correlations)
        record.validation = ValidationResult(checked_at=utc_now(), issues=issues)
        record.status = "validated"
        all_issues.extend(issues)

    all_issues.extend(_cross_record_issues(document))

    errors = sum(1 for issue in all_issues if issue.severity == "error")
    warnings = sum(1 for issue in all_issues if issue.severity == "warning")
    infos = sum(1 for issue in all_issues if issue.severity == "info")
    document.report = DocumentReport(
        checked_at=utc_now(),
        strict=strict,
        errors=errors,
        warnings=warnings,
        infos=infos,
        issues=all_issues,
    )
    document.updated_at = utc_now()
    return document


def check_property(
    record: PropertyRecord,
    property_table: dict[str, dict[str, str]],
    bounds: dict[str, dict[str, float]],
    temperature_dependent: set[str],
    correlations: dict[str, Correlation] | None = None,
) -> list[PropertyIssue]:
    issues: list[PropertyIssue] = []
    provenance = record.provenance

    missing = [
        name
        for name, value in (
            ("raw_id", provenance.raw_id),
            ("raw_sha256", provenance.raw_sha256),
            ("source_id", provenance.source_id),
            ("retrieved_at", provenance.retrieved_at),
            ("extractor", provenance.extractor),
            ("locator", provenance.locator if provenance.locator.kind else None),
        )
        if not value
    ]
    if missing:
        issues.append(
            PropertyIssue(
                severity="error",
                code="provenance_missing",
                message=f"provenance is incomplete: {', '.join(missing)}",
                hint="原本・出典・抽出箇所の無い物性値は使わない",
            )
        )
    if not provenance.url and not provenance.record:
        issues.append(
            PropertyIssue(
                severity="warning",
                code="source_locator_missing",
                message="neither a URL nor a record name is recorded for this value",
            )
        )
    if (provenance.license.id or "unknown") == "unknown":
        issues.append(
            PropertyIssue(
                severity="warning",
                code="license_unknown",
                message="the license of the source is unknown",
                hint="利用条件を確認し、必要なら `matkit fetch --license <id>` で記録する",
            )
        )

    # 導出値（相関式から計算した値）は、正規化前でも範囲を検証する。
    issues.extend(_derivation_issues(record, correlations or {}))

    if not record.property:
        issues.append(
            PropertyIssue(
                severity="warning",
                code="unmapped_property",
                message=(
                    f"property {record.name_raw!r} has no canonical key; "
                    "it is stored as extracted and not normalized"
                ),
                field="property",
                hint="`src/matkit/data/property_aliases.json` に対応を追加する",
            )
        )
        return issues

    definition = property_table.get(record.property)
    if definition is None:
        issues.append(
            PropertyIssue(
                severity="error",
                code="unknown_property_key",
                message=f"property key {record.property!r} is not in the unit property table",
                field="property",
                hint="`unit properties --json` で利用可能なキーを確認する",
            )
        )
        return issues

    if not record.value.values:
        issues.append(
            PropertyIssue(
                severity="error",
                code="value_missing",
                message="no numeric value could be extracted",
                field="value",
                hint="値の書式を確認する。推測で補完しない",
            )
        )

    if record.normalization_error is not None:
        error = record.normalization_error
        issues.append(
            PropertyIssue(
                severity="error",
                code=f"unit_{error.code}",
                message=f"unit rejected the value: {error.message}",
                field="value.unit",
                hint="値と単位の組み合わせを確認する（次元・未知単位・構文）",
            )
        )
        return issues

    if record.normalized is None:
        issues.append(
            PropertyIssue(
                severity="error",
                code="not_normalized",
                message="the value has not been normalized",
                hint="`matkit normalize <document>` を実行する",
            )
        )
        return issues

    normalized = record.normalized
    expected_values = 2 if normalized.qualifier == "range" else 1
    if len(normalized.values) != expected_values:
        issues.append(
            PropertyIssue(
                severity="error",
                code="qualifier_values_mismatch",
                message=(
                    f"qualifier {normalized.qualifier!r} needs {expected_values} value(s) "
                    f"but {len(normalized.values)} were stored"
                ),
                field="normalized.values",
            )
        )

    numbers = _numbers(normalized.values, issues)
    canonical_unit = definition.get("unit")
    if canonical_unit and normalized.unit != canonical_unit:
        issues.append(
            PropertyIssue(
                severity="warning",
                code="non_canonical_unit",
                message=(
                    f"the value is stored in {normalized.unit!r}, "
                    f"not in the canonical unit {canonical_unit!r}"
                ),
                field="normalized.unit",
            )
        )

    if record.property in temperature_dependent and not _has_temperature(record):
        issues.append(
            PropertyIssue(
                severity="warning",
                code="condition_missing",
                message=(
                    f"{record.property} depends on temperature but no measurement "
                    "temperature is recorded"
                ),
                hint="条件が原文に無い場合は補完せず、そのまま記録する",
            )
        )

    limit = bounds.get(record.property)
    if limit and numbers and normalized.unit == canonical_unit:
        for value in numbers:
            low = Decimal(str(limit["min"]))
            high = Decimal(str(limit["max"]))
            if value < low or value > high:
                issues.append(
                    PropertyIssue(
                        severity="warning",
                        code="plausibility_range",
                        message=(
                            f"{record.property} = {value} {normalized.unit} is outside the "
                            f"engineering plausibility range [{limit['min']}, {limit['max']}]"
                        ),
                        hint=str(limit.get("rationale", "")),
                        field="normalized.values",
                    )
                )

    return issues


def check_correlation(
    correlation: Correlation,
    property_table: dict[str, dict[str, str]],
) -> list[PropertyIssue]:
    """相関式（曲線フィット）の検証。係数は保存されているが値ではない。"""
    issues: list[PropertyIssue] = []
    provenance = correlation.provenance
    if not provenance.raw_id or not provenance.raw_sha256 or not provenance.extractor:
        issues.append(
            PropertyIssue(
                severity="error",
                code="provenance_missing",
                message="the correlation has no provenance (raw, hash or extractor)",
            )
        )
    if not correlation.property:
        issues.append(
            PropertyIssue(
                severity="warning",
                code="unmapped_property",
                message=(
                    f"correlation {correlation.name_raw!r} has no canonical property key; "
                    "it is stored but cannot be evaluated or normalized"
                ),
                field="property",
            )
        )
    elif correlation.property not in property_table:
        issues.append(
            PropertyIssue(
                severity="error",
                code="unknown_property_key",
                message=f"correlation property {correlation.property!r} is not in the unit table",
                field="property",
            )
        )
    if not correlation.unit:
        issues.append(
            PropertyIssue(
                severity="error",
                code="correlation_unit_missing",
                message=(
                    f"the unit of {correlation.name_raw!r} could not be parsed "
                    f"({correlation.unit_raw!r})"
                ),
                field="unit",
                hint="単位が読めないと次元を保証できないため、この相関式から値を作らない",
            )
        )
    numeric = [c for c in correlation.coefficients if c.numeric]
    if not numeric:
        issues.append(
            PropertyIssue(
                severity="error",
                code="correlation_coefficients_missing",
                message=f"no numeric coefficients were found for {correlation.name_raw!r}",
                field="coefficients",
            )
        )
    if correlation.form is None:
        issues.append(
            PropertyIssue(
                severity="warning",
                code="correlation_not_evaluable",
                message=(
                    f"{correlation.name_raw!r} cannot be evaluated: "
                    f"{correlation.form_reason or 'unknown equation form'}"
                ),
                hint="係数は保存されている。式を確認するか、評価できる別の出典を使う",
            )
        )
    if correlation.data_range is None or not correlation.data_range.raw:
        issues.append(
            PropertyIssue(
                severity="warning",
                code="correlation_range_missing",
                message=(
                    f"{correlation.name_raw!r} has no validity range; "
                    "values may be used out of range"
                ),
                field="data_range",
            )
        )
    return issues


def _derivation_issues(
    record: PropertyRecord, correlations: dict[str, Correlation]
) -> list[PropertyIssue]:
    """導出値（相関式から計算した値）の検証。"""
    derivation = record.derivation
    if derivation is None:
        return []
    issues: list[PropertyIssue] = []
    correlation = correlations.get(derivation.correlation_id)
    if correlation is None:
        issues.append(
            PropertyIssue(
                severity="error",
                code="derivation_unknown_correlation",
                message=(
                    f"the value was derived from {derivation.correlation_id!r}, "
                    "which is not in this document"
                ),
                field="derivation.correlation_id",
            )
        )
        return issues
    temperature = _decimal(derivation.temperature_k)
    data_range = correlation.data_range
    equation_range = correlation.equation_range or data_range
    for name, limit in (("data_range", data_range), ("equation_range", equation_range)):
        if limit is None or temperature is None:
            continue
        low = _decimal(limit.low)
        high = _decimal(limit.high)
        if low is None or high is None:
            continue
        if temperature < low or temperature > high:
            issues.append(
                PropertyIssue(
                    severity="warning",
                    code="derivation_outside_range",
                    message=(
                        f"{derivation.temperature_k} K is outside the {name} "
                        f"[{limit.low}, {limit.high}] of the source correlation"
                    ),
                    hint="範囲外の値は外挿であり、資料の保証範囲外",
                    field="derivation.temperature_k",
                )
            )
            break
    return issues


def _decimal(text: str | None) -> Decimal | None:
    if text is None:
        return None
    try:
        return Decimal(str(text))
    except InvalidOperation:
        return None


def _numbers(values: list[str], issues: list[PropertyIssue]) -> list[Decimal]:
    numbers: list[Decimal] = []
    for text in values:
        try:
            value = Decimal(text)
        except InvalidOperation:
            issues.append(
                PropertyIssue(
                    severity="error",
                    code="invalid_number",
                    message=f"{text!r} is not a decimal number",
                    field="normalized.values",
                )
            )
            continue
        if not value.is_finite():
            issues.append(
                PropertyIssue(
                    severity="error",
                    code="invalid_number",
                    message=f"{text!r} is not finite",
                    field="normalized.values",
                )
            )
            continue
        numbers.append(value)
    return numbers


def _condition_fingerprint(record: PropertyRecord) -> tuple[str, ...]:
    """条件と適用範囲（グレード・RRR など）をまとめた比較用の指紋。"""
    conditions = [condition.text or "" for condition in record.conditions]
    applicability = [f"{key}={value}" for key, value in sorted(record.applicability.items())]
    return tuple(conditions + applicability)


def _has_temperature(record: PropertyRecord) -> bool:
    return any(condition.name == "temperature" for condition in record.conditions)


def _cross_record_issues(document: MaterialDocument) -> list[PropertyIssue]:
    """同じ物性が複数あるときの重複・矛盾を warning として報告する。"""
    issues: list[PropertyIssue] = []
    groups: dict[str, list[PropertyRecord]] = defaultdict(list)
    for record in document.properties:
        if record.property:
            groups[record.property].append(record)
    for key, records in groups.items():
        seen: dict[tuple[tuple[str, ...], str, str], str] = {}
        for record in records:
            normalized = record.normalized
            if normalized is None:
                continue
            fingerprint = (
                _condition_fingerprint(record),
                normalized.qualifier,
                ",".join(normalized.values),
            )
            if fingerprint in seen:
                issues.append(
                    PropertyIssue(
                        severity="warning",
                        code="duplicate_property",
                        message=f"{key} is extracted twice from the same conditions",
                        hint=f"duplicates: {seen[fingerprint]}, {record.provenance.raw_id}",
                    )
                )
            else:
                seen[fingerprint] = record.provenance.raw_id
        values = {
            (record.normalized.qualifier, tuple(record.normalized.values))
            for record in records
            if record.normalized is not None
        }
        conditions = {_condition_fingerprint(record) for record in records}
        if len(values) > 1 and len(conditions) == 1:
            issues.append(
                PropertyIssue(
                    severity="warning",
                    code="conflicting_values",
                    message=(f"{key} has {len(values)} different values under the same conditions"),
                    hint="条件（温度・状態・グレード）で区別できるか確認する。平均で置き換えない",
                )
            )
    return issues
