"""温度の厳密換算（K / °C / °F / R）。

絶対温度と温度差を混同しない。要求条件の突き合わせには絶対温度だけを使い、
温度差（ΔK・Δ°C）を渡されたら明示的に拒否する。係数はすべて定義値なので
`Fraction` で誤差なく扱う。
"""

from __future__ import annotations

import re
from fractions import Fraction

from matkit.units.decimal import format_fraction


class TemperatureError(ValueError):
    """温度として解釈できない、または絶対温度として使えない。"""

    code = "temperature"

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


#: 単位表記の正規化（空白・大文字小文字・代替表記）。
_UNIT_ALIASES = {
    "k": "K",
    "kelvin": "K",
    "°c": "°C",
    "c": "°C",
    "celsius": "°C",
    "centigrade": "°C",
    "degc": "°C",
    "degreec": "°C",
    "°f": "°F",
    "f": "°F",
    "fahrenheit": "°F",
    "degf": "°F",
    "degreef": "°F",
    "r": "R",
    "°r": "R",
    "rankine": "R",
}

_DELTA_UNITS = {"δk", "δ°c", "δ°f", "dk", "d°c", "d°f", "delta_k", "delta_c"}

#: 定義値（exact）。0 K = -273.15 °C = -459.67 °F。
_CELSIUS_OFFSET = Fraction(27315, 100)
_FAHRENHEIT_OFFSET = Fraction(45967, 100)
_RANKINE_SCALE = Fraction(5, 9)

_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def normalize_unit(unit: str) -> str:
    """単位表記を `K` / `°C` / `°F` / `R` に正規化する。"""
    text = unit.strip().replace("−", "-").replace("　", "")
    key = text.replace(" ", "").lower()
    if key in _DELTA_UNITS:
        raise TemperatureError(
            f"温度差 {unit!r} は絶対温度の条件比較に使えない",
            hint="絶対温度（K / °C / °F）で指定する。温度差は別の条件として扱う",
        )
    try:
        return _UNIT_ALIASES[key]
    except KeyError:
        raise TemperatureError(
            f"未対応の温度単位: {unit!r}",
            hint="K / °C / °F / R のいずれかで指定する",
        ) from None


def parse_number(text: str) -> Fraction:
    """十進表記を厳密な有理数にする（指数表記も可、NaN・Inf は拒否）。"""
    stripped = str(text).strip().replace("−", "-")
    if not _NUMBER.match(stripped):
        raise TemperatureError(
            f"数値として読めない: {text!r}", hint="十進表記（例: 300 / 20 / 77.35）で指定する"
        )
    return Fraction(stripped)


def to_kelvin(value: str | int | Fraction, unit: str) -> Fraction:
    """絶対温度を K の `Fraction` にする。オフセット付きの換算を含む。"""
    resolved = normalize_unit(unit)
    number = value if isinstance(value, Fraction) else parse_number(str(value))
    if resolved == "K":
        return number
    if resolved == "°C":
        return number + _CELSIUS_OFFSET
    if resolved == "°F":
        return (number + _FAHRENHEIT_OFFSET) * _RANKINE_SCALE
    return number * _RANKINE_SCALE  # R


def format_kelvin(value_k: Fraction, *, digits: int = 12) -> str:
    """K の値を十進文字列にする（丸め規則は `format_fraction`）。"""
    return format_fraction(value_k, digits=digits)


def to_celsius(value_k: Fraction) -> Fraction:
    return value_k - _CELSIUS_OFFSET


def kelvin_range_text(low: Fraction | None, high: Fraction | None) -> str:
    """要求・値の温度範囲を人が読める形にする（K）。"""
    if low is not None and high is not None:
        return f"{format_kelvin(low)}–{format_kelvin(high)} K"
    if low is not None:
        return f"≥ {format_kelvin(low)} K"
    if high is not None:
        return f"≤ {format_kelvin(high)} K"
    return "指定なし"
