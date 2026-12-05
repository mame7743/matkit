"""温度の厳密換算と十進整形（`matkit.units` の最初の部分）。

基準は定義値（0 K = -273.15 °C = -459.67 °F、1 °F 間隔 = 5/9 K）。
既存 Go `unit` の出力を正解にはしない。
"""

from __future__ import annotations

from fractions import Fraction

import pytest

from matkit.units import TemperatureError, format_fraction, to_kelvin


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        ("300", "K", Fraction(300)),
        ("0", "K", Fraction(0)),
        ("20", "°C", Fraction(29315, 100)),
        ("0", "°C", Fraction(27315, 100)),
        ("-40", "°C", Fraction(23315, 100)),
        ("32", "°F", Fraction(27315, 100)),
        ("212", "°F", Fraction(37315, 100)),
        ("-459.67", "°F", Fraction(0)),
        ("491.67", "R", Fraction(27315, 100)),
        ("0", "R", Fraction(0)),
        ("1e2", "K", Fraction(100)),
    ],
)
def test_absolute_temperature_is_converted_exactly(
    value: str, unit: str, expected: Fraction
) -> None:
    assert to_kelvin(value, unit) == expected


@pytest.mark.parametrize("unit", ["k", "K", " kelvin ", "Kelvin"])
def test_kelvin_aliases(unit: str) -> None:
    assert to_kelvin("300", unit) == 300


@pytest.mark.parametrize("unit", ["°c", "C", "degC", "celsius"])
def test_celsius_aliases(unit: str) -> None:
    assert to_kelvin("0", unit) == Fraction(27315, 100)


@pytest.mark.parametrize("unit", ["ΔK", "Δ°C", "delta_K", "dK"])
def test_temperature_difference_is_rejected(unit: str) -> None:
    with pytest.raises(TemperatureError) as excinfo:
        to_kelvin("10", unit)
    assert "温度差" in excinfo.value.message


@pytest.mark.parametrize("unit", ["psi", "K2", ""])
def test_unknown_unit_is_rejected(unit: str) -> None:
    with pytest.raises(TemperatureError):
        to_kelvin("10", unit)


@pytest.mark.parametrize("text", ["", "abc", "NaN", "Inf", "1,5", "300 K"])
def test_invalid_number_is_rejected(text: str) -> None:
    with pytest.raises(TemperatureError):
        to_kelvin(text, "K")


def test_formats_terminating_decimals_exactly() -> None:
    assert format_fraction(Fraction(1, 4)) == "0.25"
    assert format_fraction(Fraction(27315, 100)) == "273.15"
    assert format_fraction(Fraction(-5, 2)) == "-2.5"
    assert format_fraction(Fraction(0)) == "0"
    assert format_fraction(Fraction(300)) == "300"


def test_non_terminating_decimals_keep_documented_precision() -> None:
    # 1 Torr = 101325/760 Pa。有限小数ではないので 12 有効桁で丸める。
    assert format_fraction(Fraction(101325, 760)) == "133.322368421"
    assert format_fraction(Fraction(1, 3)) == "0.333333333333"


def test_small_and_large_values_use_exponent_notation() -> None:
    assert format_fraction(Fraction(1, 10**9)) == "1e-9"
    assert format_fraction(Fraction(10**22, 3)) == "3.33333333333e+21"


def test_digits_must_be_positive() -> None:
    with pytest.raises(ValueError):
        format_fraction(Fraction(1, 3), digits=0)
