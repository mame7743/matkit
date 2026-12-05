"""単位・温度の内製実装（`unit` の置き換えを段階的に進める）。

現時点では温度の厳密換算と十進整形だけを持つ。次に単位式のパーサ、
次元、qualifier を追加する。`unit` との互換は適合コーパスで確認する。
"""

from __future__ import annotations

from matkit.units.decimal import SIGNIFICANT_DIGITS, format_fraction
from matkit.units.temperature import TemperatureError, format_kelvin, to_kelvin

__all__ = [
    "SIGNIFICANT_DIGITS",
    "TemperatureError",
    "format_fraction",
    "format_kelvin",
    "to_kelvin",
]
