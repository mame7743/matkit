"""人が読む出力（`--json` を付けないときの表示）。

機械可読な出力は CLI の JSON エンベロープが担う。ここでは JSON に含まれない
情報を足さない（表示の都合で値を丸めたり、無い条件を補ったりしない）。
"""

from __future__ import annotations

from matkit.coverage import CoverageItem, CoverageReport
from matkit.models import MaterialDocument, PropertyRecord, RawRecord
from matkit.sources.base import SearchHit


def render_raw(record: RawRecord) -> str:
    lines = [
        f"raw_id     : {record.raw_id}",
        f"source     : {record.source_id} ({record.source_label})",
        f"url        : {record.url or '-'}",
        f"record     : {record.record or '-'}",
        f"retrieved  : {record.retrieved_at.isoformat()}",
        f"http_status: {record.http_status if record.http_status is not None else '-'}",
        f"content    : {record.content_type or '-'} ({record.byte_size} bytes)",
        f"sha256     : {record.sha256}",
        f"path       : {record.path}",
        f"license    : {record.license.id} (attribution: {record.license.attribution or '-'})",
        f"robots     : {_robots_summary(record)}",
        f"material   : {record.material_key or record.material_hint or '-'}",
    ]
    for note in record.notes:
        lines.append(f"note       : {note}")
    return "\n".join(lines)


def _robots_summary(record: RawRecord) -> str:
    if not record.access.robots_checked:
        return "not checked"
    allowed = record.access.robots_allowed
    if allowed is None:
        verdict = "unknown"
    elif allowed:
        verdict = "allowed"
    else:
        verdict = "disallowed"
    return f"{verdict} ({record.access.min_interval_s}s interval)"


def render_search(hits: list[SearchHit]) -> str:
    if not hits:
        return (
            "no registered source matched this query\n"
            "matkit は宣言済みのカタログと取得先だけを返す（推測で URL を作らない）。"
        )
    lines = []
    for hit in hits:
        lines.append(
            f"{hit.source_id:<10} {hit.material_name or '-':<12} "
            f"{'verified' if hit.verified else 'unverified':<10} {hit.url}"
        )
        if hit.note:
            lines.append(f"{'':<10} {hit.note}")
        lines.append(f"{'':<10} license: {hit.license_id}")
    return "\n".join(lines)


def render_document(document: MaterialDocument, *, show_provenance: bool = False) -> str:
    material = document.material
    header = [f"Material: {material.name}"]
    extras = [
        f"{key}={value}"
        for key, value in (
            ("key", material.key),
            ("symbol", material.symbol),
            ("grade", material.grade),
            ("standard", material.standard),
        )
        if value
    ]
    if extras:
        header.append(" (" + ", ".join(extras) + ")")
    lines = ["".join(header)]
    for reference in document.raws:
        lines.append(
            f"  raw {reference.raw_id} <- {reference.source_id}: "
            f"{reference.url or reference.record or '-'}"
        )
        retrieved = reference.retrieved_at.isoformat()
        lines.append(
            f"      sha256={reference.sha256[:16]}... retrieved={retrieved} "
            f"license={reference.license.id}"
        )
    lines.append("")
    lines.append(f"Properties ({len(document.properties)})")
    for record in document.properties:
        lines.extend(_render_property(record, show_provenance=show_provenance))
    if document.correlations:
        lines.append("")
        lines.extend(_render_correlations(document))
    if document.report is not None:
        lines.append("")
        lines.extend(render_report(document))
    return "\n".join(lines)


def _render_correlations(document: MaterialDocument) -> list[str]:
    lines = [f"Correlations ({len(document.correlations)})  曲線フィット係数（物性値ではない）"]
    for correlation in document.correlations:
        variant = ", ".join(f"{k}={v}" for k, v in correlation.variant.items())
        heading = f"  {correlation.property or '(unmapped)'} [{correlation.name_raw}]"
        if variant:
            heading += f" ({variant})"
        lines.append(heading)
        lines.append(
            f"    unit      : {correlation.unit or '?'} "
            f"({correlation.unit_raw or '-'})"
            + (f" x scale {correlation.coefficient_scale}" if correlation.coefficient_scale else "")
        )
        coefficients = ", ".join(
            f"{coefficient.symbol}={coefficient.value}" for coefficient in correlation.coefficients
        )
        lines.append(f"    coeffs    : {coefficients}")
        if correlation.data_range and correlation.data_range.raw:
            lines.append(f"    range     : {correlation.data_range.raw}")
        if correlation.curve_fit_error:
            lines.append(f"    fit error : {correlation.curve_fit_error} %")
        if correlation.form:
            lines.append(f"    form      : {correlation.form}")
        else:
            lines.append(f"    form      : - ({correlation.form_reason or 'unknown'})")
        for note in correlation.notes:
            lines.append(f"    note      : {note}")
    return lines


def _render_property(record: PropertyRecord, *, show_provenance: bool) -> list[str]:
    key = record.property or "(unmapped)"
    conditions = ", ".join(
        condition.text or "" for condition in record.conditions if condition.text
    )
    lines = [f"  {key} [{record.name_raw}]{' (' + conditions + ')' if conditions else ''}"]
    extracted = f"{' '.join(record.value.values) or '?'} {record.value.unit or ''}".strip()
    extracted = (
        f"{record.value.qualifier} {extracted}" if record.value.qualifier != "exact" else extracted
    )
    lines.append(f"    extracted : {_raw_text(record)}")
    if record.normalized is not None:
        values = " .. ".join(record.normalized.values)
        lines.append(
            f"    normalized: {record.normalized.qualifier} {values} {record.normalized.unit}"
        )
    elif record.normalization_error is not None:
        lines.append(
            f"    normalized: failed ({record.normalization_error.code}) "
            f"{record.normalization_error.message}"
        )
    else:
        lines.append(f"    normalized: - (extracted as {extracted or '?'})")
    if show_provenance:
        locator = record.provenance.locator
        detail = ", ".join(f"{k}={v}" for k, v in locator.detail.items() if k != "header")
        lines.append(f"    provenance: {record.provenance.raw_id} {locator.kind} {detail}".rstrip())
        lines.append(f"    citation  : {record.provenance.citation}")
    for note in record.notes:
        lines.append(f"    note      : {note}")
    for issue in record.validation.issues if record.validation else []:
        lines.append(f"    {issue.severity:<7}   : [{issue.code}] {issue.message}")
    return lines


def _raw_text(record: PropertyRecord) -> str:
    return (record.raw_text or "(empty)").strip()


def render_report(document: MaterialDocument) -> list[str]:
    report = document.report
    if report is None:
        return ["Validation: not run (`matkit check`)"]
    lines = [
        f"Validation: {report.errors} error(s), {report.warnings} warning(s), "
        f"{report.infos} info(s){' [strict]' if report.strict else ''}"
    ]
    for issue in report.issues:
        location = f" <{issue.field}>" if issue.field else ""
        lines.append(f"  [{issue.severity}] {issue.code}: {issue.message}{location}")
        if issue.hint:
            lines.append(f"      hint: {issue.hint}")
    return lines


def render_coverage(report: CoverageReport) -> str:
    material = ", ".join(
        f"{key}={value}"
        for key, value in (
            ("key", report.material.get("key")),
            ("standard", report.material.get("standard")),
            ("grade", report.material.get("grade")),
        )
        if value
    )
    lines = [
        f"Coverage: {report.profile_id} rev.{report.revision}",
        f"material: {material or '(未指定)'}",
        f"store   : {report.store_root}",
        f"state   : {_summary_text(report.summary)}",
        "",
    ]
    width = max([len(item.property) for item in report.items] + [8])
    for item in report.items:
        counts = item.counts
        cells = (
            f"{counts.get('total', 0):>3} 値 "
            f"(match {counts.get('match', 0)} / "
            f"mismatch {counts.get('mismatch', 0)} / "
            f"unknown {counts.get('unknown', 0)})"
        )
        lines.append(f"{item.property:<{width}}  {item.state:<19} {cells}")
        requirement = _coverage_requirement_text(item)
        lines.append(f"{'':<{width}}  要求: {requirement}")
        for reason in item.reasons:
            lines.append(f"{'':<{width}}  - [{reason.code}] {reason.detail}")
        for candidate in item.candidates:
            if not (candidate.source_verified or candidate.adopted or candidate.review_stale):
                continue
            marks = []
            if candidate.source_verified:
                marks.append("照合済み")
            if candidate.adopted:
                marks.append("採用")
                if candidate.adoption_purpose:
                    marks.append(f"用途={candidate.adoption_purpose}")
            if candidate.review_stale:
                marks.append("記録は失効")
            lines.append(
                f"{'':<{width}}    {candidate.value_raw} [{candidate.value_basis}] "
                + " / ".join(marks)
            )
    if report.excluded_documents:
        lines.append("")
        lines.append(f"対象外の文書 ({len(report.excluded_documents)})")
        for excluded in report.excluded_documents:
            key = excluded.get("material_key") or "(記載なし)"
            lines.append(f"  {excluded['path']}  material={key}  {excluded['reason']}")
    if report.missing_properties:
        lines.append("")
        lines.append("要求に無い主要物性: " + ", ".join(report.missing_properties))
    lines.append("")
    lines.extend(f"note: {note}" for note in report.limitations)
    return "\n".join(lines)


def _summary_text(summary: dict[str, int]) -> str:
    states = ["missing", "candidate", "acquired_unverified", "verified", "accepted"]
    parts = [f"{state} {summary.get(state, 0)}" for state in states]
    return f"要求 {summary.get('requirements', 0)} 件 / " + ", ".join(parts)


def _coverage_requirement_text(item: CoverageItem) -> str:
    temperature = item.temperature
    kind = temperature.get("kind")
    if kind == "point":
        text = f"{temperature.get('value')} {temperature.get('unit')}"
    elif kind == "range":
        text = f"{temperature.get('low')}–{temperature.get('high')} {temperature.get('unit')}"
    else:
        text = "温度の指定なし"
    parts = [text, "値種別 " + ", ".join(item.allowed_value_basis)]
    if item.conditions:
        parts.append("条件 " + ", ".join(f"{k}={v}" for k, v in sorted(item.conditions.items())))
    return " / ".join(parts)
