"""相関式（曲線フィット）の評価。

NIST などの資料は物性値を係数として与える。matkit は係数を保存し、
`matkit evaluate` で指定温度の値を計算する。計算した値は **測定値ではなく導出値** なので
`PropertyRecord.derivation` に相関式 ID・温度・適合誤差・丸めを残す。

評価できるのは `form` が認識できている相関式だけ。式を推測して評価しない。
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, localcontext

from matkit.errors import DataError
from matkit.models import (
    Condition,
    Correlation,
    Derivation,
    MaterialDocument,
    PropertyRecord,
    Provenance,
    Quantity,
)
from matkit.unit_cli import UnitBridge

#: 計算結果の有効桁数。資料の適合誤差（1〜10%）に対して十分で、ノイズを増やさない。
SIGNIFICANT_DIGITS = 10

_PRECISION = 28
_TEMPERATURE_RE = re.compile(
    r"^\s*(?P<value>[-+]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?P<unit>[A-Za-z°\"']*)\s*$"
)


class EvaluationError(DataError):
    code = "evaluation_failed"


def temperature_to_kelvin(text: str, bridge: UnitBridge) -> str:
    """``300``、``300K``、``20°C`` を K の十進文字列にする（換算は `unit`）。"""
    match = _TEMPERATURE_RE.match(text)
    if not match:
        raise EvaluationError(
            f"cannot read temperature: {text!r}",
            hint="例: --temperature 300 / --temperature 300K / --temperature 20°C",
        )
    value = match.group("value")
    unit = match.group("unit") or "K"
    if unit in {"K", "k"}:
        return value
    return bridge.convert(value, unit, "K")


def evaluate_correlation(correlation: Correlation, temperature_k: str) -> str:
    """相関式 1 本を温度 1 点で評価し、十進文字列を返す。"""
    if correlation.form is None:
        raise EvaluationError(
            f"correlation {correlation.id} cannot be evaluated: "
            f"{correlation.form_reason or 'the equation form is unknown'}",
            hint="係数は保存されている。式を確認して対応するか、別の出典を使う。",
        )
    if not correlation.unit:
        raise EvaluationError(
            f"correlation {correlation.id} has no usable unit ({correlation.unit_raw!r})",
            hint="単位が読めないため値の次元を保証できない。原文の単位表記を確認する。",
        )
    if not _has_all_coefficients(correlation):
        missing = ",".join(_missing_symbols(correlation))
        raise EvaluationError(
            f"correlation {correlation.id} is missing coefficient(s): {missing}",
        )
    try:
        temperature = Decimal(temperature_k)
    except InvalidOperation as exc:
        raise EvaluationError(f"invalid temperature: {temperature_k!r}") from exc
    if temperature <= 0:
        raise EvaluationError(
            f"temperature must be positive for a logarithmic fit: {temperature_k}",
            hint="対数・平方根を含む式は 0 K で定義されない",
        )
    coefficients = _coefficient_map(correlation)
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        if correlation.form == "log10_polynomial":
            value = _evaluate_log10_polynomial(coefficients, temperature)
        elif correlation.form == "log10_rational_sqrt":
            value = _evaluate_log10_rational_sqrt(coefficients, temperature)
        else:  # pragma: no cover - Literal で制限済み
            raise EvaluationError(f"unsupported form: {correlation.form}")
        if correlation.coefficient_scale:
            value = value * Decimal(correlation.coefficient_scale)
        return _format(value)


def _evaluate_log10_polynomial(coefficients: dict[str, Decimal], temperature: Decimal) -> Decimal:
    """y = 10^(a + b·log10T + c·(log10T)^2 + … + i·(log10T)^8)"""
    log_t = temperature.log10()
    total = Decimal(0)
    power = Decimal(1)
    for symbol in "abcdefghi":
        coefficient = coefficients.get(symbol)
        if coefficient is not None:
            total += coefficient * power
        power *= log_t
    return Decimal(10) ** total


def _evaluate_log10_rational_sqrt(
    coefficients: dict[str, Decimal], temperature: Decimal
) -> Decimal:
    """k = 10^((a + c√T + eT + gT^1.5 + iT²) / (1 + b√T + dT + fT^1.5 + hT²))"""
    root = temperature.sqrt()
    numerator = (
        _c(coefficients, "a")
        + _c(coefficients, "c") * root
        + _c(coefficients, "e") * temperature
        + _c(coefficients, "g") * (root**3)
        + _c(coefficients, "i") * (temperature**2)
    )
    denominator = (
        Decimal(1)
        + _c(coefficients, "b") * root
        + _c(coefficients, "d") * temperature
        + _c(coefficients, "f") * (root**3)
        + _c(coefficients, "h") * (temperature**2)
    )
    if denominator == 0:
        raise EvaluationError("the curve-fit denominator is zero at this temperature")
    return Decimal(10) ** (numerator / denominator)


def _c(coefficients: dict[str, Decimal], symbol: str) -> Decimal:
    return coefficients.get(symbol, Decimal(0))


def _coefficient_map(correlation: Correlation) -> dict[str, Decimal]:
    values: dict[str, Decimal] = {}
    for coefficient in correlation.coefficients:
        if not coefficient.numeric:
            continue
        try:
            values[coefficient.symbol] = Decimal(coefficient.value)
        except InvalidOperation:
            continue
    return values


def _has_all_coefficients(correlation: Correlation) -> bool:
    if correlation.form == "log10_rational_sqrt":
        return not _missing_symbols(correlation, "abcdefghi")
    return not _missing_symbols(correlation, "ab")


def _missing_symbols(correlation: Correlation, required: str = "abc") -> list[str]:
    present = {c.symbol for c in correlation.coefficients if c.numeric}
    return [symbol for symbol in required if symbol not in present]


def _format(value: Decimal) -> str:
    """有効桁数を絞った十進文字列（指数表記を使わない）。"""
    with localcontext() as ctx:
        ctx.prec = SIGNIFICANT_DIGITS
        rounded = +value
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def evaluate_document(
    document: MaterialDocument,
    bridge: UnitBridge,
    *,
    temperatures: list[str],
    properties: list[str] | None = None,
) -> tuple[list[PropertyRecord], list[str]]:
    """文書内の相関式を評価し、導出値を物性値として追加する。

    戻り値は (追加した物性値, 警告メッセージ)。1 件も評価できなければ例外。
    """
    if not temperatures:
        raise EvaluationError("at least one temperature is required", hint="--temperature 300")
    kelvins = [temperature_to_kelvin(text, bridge) for text in temperatures]
    targets = [
        correlation
        for correlation in document.correlations
        if correlation.property and (properties is None or correlation.property in properties)
    ]
    if not targets:
        known = ", ".join(sorted({c.property for c in document.correlations if c.property}))
        raise EvaluationError(
            "no evaluable correlation matched the requested properties",
            hint=f"この文書の相関式の物性: {known or 'なし'}",
        )

    added: list[PropertyRecord] = []
    messages: list[str] = []
    material_key = document.material.key or document.material.name
    for index, correlation in enumerate(targets, start=1):
        for temperature in kelvins:
            try:
                value = evaluate_correlation(correlation, temperature)
            except EvaluationError as exc:
                messages.append(str(exc))
                continue
            added.append(
                _derived_record(
                    document,
                    correlation,
                    value=value,
                    temperature_k=temperature,
                    index=index,
                    material_key=material_key,
                )
            )
    if not added:
        raise EvaluationError(
            "no correlation could be evaluated: " + "; ".join(messages[:3]),
            hint="`matkit inspect <document>` で form と form_reason を確認する",
        )
    return added, messages


def _derived_record(
    document: MaterialDocument,
    correlation: Correlation,
    *,
    value: str,
    temperature_k: str,
    index: int,
    material_key: str,
) -> PropertyRecord:
    conditions = [
        Condition(
            name="temperature",
            quantity=Quantity(qualifier="exact", values=[temperature_k], unit="K", unit_raw="K"),
            text=f"T = {temperature_k} K",
        )
    ]
    applicability = {
        "basis": "published curve fit (not a measurement)",
        "correlation_id": correlation.id,
    }
    if correlation.data_range and correlation.data_range.raw:
        applicability["data_range"] = correlation.data_range.raw
    if correlation.curve_fit_error:
        applicability["curve_fit_error_percent"] = correlation.curve_fit_error
    for key, value_of_variant in correlation.variant.items():
        applicability[key.lower()] = value_of_variant
    provenance = Provenance(
        raw_id=correlation.provenance.raw_id,
        raw_sha256=correlation.provenance.raw_sha256,
        source_id=correlation.provenance.source_id,
        url=correlation.provenance.url,
        record=correlation.provenance.record,
        retrieved_at=correlation.provenance.retrieved_at,
        license=correlation.provenance.license,
        extractor=f"{correlation.provenance.extractor}+evaluate/0.1.0",
        locator=correlation.provenance.locator,
        citation=correlation.provenance.citation,
    )
    return PropertyRecord(
        id=f"{material_key}:{correlation.property}:eval{index:02d}:T{temperature_k}",
        property=correlation.property,
        name_raw=correlation.name_raw,
        value=Quantity(
            qualifier="exact",
            values=[value],
            unit=correlation.unit,
            unit_raw=correlation.unit,
        ),
        raw_text=f"{value} {correlation.unit or ''}".strip(),
        conditions=conditions,
        applicability=applicability,
        status="extracted",
        derivation=Derivation(
            correlation_id=correlation.id,
            form=correlation.form or "",
            temperature_k=temperature_k,
            curve_fit_error=correlation.curve_fit_error,
            coefficient_scale=correlation.coefficient_scale,
            rounding=f"{SIGNIFICANT_DIGITS} significant digits",
        ),
        provenance=provenance,
        notes=[
            "derived value: computed from the published curve fit at the stated temperature",
            "not a measured value; report the fit error together with this number",
        ],
    )


__all__ = [
    "EvaluationError",
    "evaluate_correlation",
    "evaluate_document",
    "temperature_to_kelvin",
]
