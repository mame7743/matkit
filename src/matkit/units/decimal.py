"""有理数から十進文字列への整形。

丸め規則をここ 1 か所に固定する。定義から決まる換算（温度のオフセットなど）は
有限小数になるので誤差なく表せる。無限小数になる場合は有効桁数を明示して丸め、
`derivation` などの記録に同じ規則を書く。
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction

#: 有限小数で表せないときに残す有効桁数（丸めは half-even）。
SIGNIFICANT_DIGITS = 12

#: これより大きい/小さい絶対値は指数表記にする（端末表示と文字列長のため）。
_EXPONENT_HIGH = 21
_EXPONENT_LOW = -7


def _terminating_places(denominator: int) -> int | None:
    """2 と 5 だけで割り切れるなら必要な小数桁数、そうでなければ None。"""
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        return None
    return max(twos, fives)


def format_fraction(value: Fraction, *, digits: int = SIGNIFICANT_DIGITS) -> str:
    """有限小数は正確に、無限小数は `digits` 有効桁（half-even）で返す。"""
    if digits < 1:
        raise ValueError("digits must be >= 1")
    if value == 0:
        return "0"

    places = _terminating_places(value.denominator)
    if places is None:
        with localcontext() as context:
            context.prec = digits
            context.rounding = ROUND_HALF_EVEN
            return _plain(Decimal(value.numerator) / Decimal(value.denominator))

    with localcontext() as context:
        context.prec = max(places + len(str(abs(value.numerator))) + 4, 28)
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return _trim(_plain(decimal))


def _plain(decimal: Decimal) -> str:
    if decimal == 0:
        return "0"
    exponent = decimal.adjusted()
    if exponent >= _EXPONENT_HIGH or exponent <= _EXPONENT_LOW:
        mantissa, _, exp = format(decimal.normalize(), "E").partition("E")
        sign = "-" if exp.startswith("-") else "+"
        return f"{mantissa}e{sign}{exp.lstrip('+-').lstrip('0') or '0'}"
    return format(decimal, "f")


def _trim(text: str) -> str:
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text
