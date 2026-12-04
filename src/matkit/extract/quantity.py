"""測定値テキストの解釈（表記の正規化・値と単位の分離・条件の抽出）。

ここで行うのは **表記の書き換えだけ** で、単位換算はしない。換算・次元検証は
`unit` に任せる。解釈できないテキストは推測せず、値・単位を None のまま残す。
"""

from __future__ import annotations

import re

from matkit.models import Condition, Qualifier, Quantity

_SUPERSCRIPT = {
    "⁰": "0",
    "¹": "1",
    "²": "2",
    "³": "3",
    "⁴": "4",
    "⁵": "5",
    "⁶": "6",
    "⁷": "7",
    "⁸": "8",
    "⁹": "9",
    "⁻": "-",
    "⁺": "+",
}

#: ゼロ幅文字はデータシートの PDF コピーで混入しやすい。表記から除去する。
_ZERO_WIDTH = "\u200b\u200c\u200d\u2060\ufeff"

_QUALIFIERS: list[tuple[str, Qualifier]] = [
    (">=", "gte"),
    ("≥", "gte"),
    ("<=", "lte"),
    ("≤", "lte"),
    ("=>", "gte"),
    ("=<", "lte"),
    (">", "gt"),
    ("<", "lt"),
    ("~", "approx"),
    ("≈", "approx"),
]

_NUMBER = r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?|[-+]?\.\d+(?:[eE][-+]?\d+)?"
_NUMBER_RE = re.compile(rf"^(?:{_NUMBER})$")
_LEADING_NUMBER_RE = re.compile(rf"^{_NUMBER}")

#: 単位式として妥当な形だけを単位とみなす（数値の断片や文章を単位にしない）。
_UNIT_SHAPE_RE = re.compile(r"^(?:[A-Za-z°µμΩ%]|1/)[A-Za-z0-9°µμΩ%^*/().·⋅]*$")
_MAX_UNIT_LEN = 40

_TEMP_RE = re.compile(
    r"^(?P<value>[-+]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?P<unit>°C|°F|K)\b",
)
_PAREN_RE = re.compile(r"\(([^()]*)\)")


def normalize_notation(text: str) -> str:
    """データシート表記を ASCII の測定値表記にする（換算はしない）。

    ``16.64×10⁻⁶ /K`` → ``16.64e-6 /K`` / ``N/mm²`` → ``N/mm^2`` /
    ``−40 °C`` → ``-40 °C``
    """
    out: list[str] = []
    superscript_run = ""
    for char in text:
        if char in _ZERO_WIDTH:
            continue
        if char in _SUPERSCRIPT:
            superscript_run += _SUPERSCRIPT[char]
            continue
        if superscript_run:
            out.append("^" + superscript_run)
            superscript_run = ""
        if char == "−":
            out.append("-")
        elif char in "·⋅∙×":
            out.append("*")
        elif char == "\u00a0":
            out.append(" ")
        else:
            out.append(char)
    if superscript_run:
        out.append("^" + superscript_run)
    text = "".join(out)

    # "16.64*10^-6" のような 10 の累乗表記を指数表記にする。中黒・× は
    # normalize_notation で "*" になっている。
    exponent_re = re.compile(
        r"(?P<mantissa>\d+(?:\.\d+)?)\s*(?:\*|[xX])\s*10\s*\^?\s*(?P<exp>[-+]?\d+)"
    )
    text = exponent_re.sub(lambda m: f"{m.group('mantissa')}e{m.group('exp')}", text)

    text = re.sub(r"\s+", " ", text).strip()
    return text


def looks_like_unit(text: str | None) -> bool:
    """単位式らしい文字列か。表の値を「物性値」として採用するかの判定に使う。"""
    if not text:
        return False
    candidate = normalize_notation(text).strip()
    if not candidate or len(candidate) > _MAX_UNIT_LEN:
        return False
    return bool(_UNIT_SHAPE_RE.match(candidate))


def normalize_unit_text(unit: str | None) -> str | None:
    """単位テキストを `unit` が読める形へ整える。

    ``/K`` のように先頭が ``/`` の表記は ``1/K`` にする。これは換算ではなく
    表記の補完であり、``unit`` の文法（単位式は因子から始まる）に合わせるため。
    """
    if unit is None:
        return None
    cleaned = normalize_notation(unit).strip()
    if not cleaned:
        return None
    if cleaned.startswith("/"):
        cleaned = "1" + cleaned
    return cleaned


def split_quantity(text: str) -> Quantity:
    """``"≥ 250 MPa"``、``"190–210 GPa"``、``"0.34"`` を分解する。"""
    cleaned = normalize_notation(text)
    qualifier: Qualifier = "exact"
    body = cleaned
    for prefix, name in _QUALIFIERS:
        if body.startswith(prefix):
            qualifier = name
            body = body[len(prefix) :].strip()
            break

    range_parts = _split_range(body)
    if range_parts is not None:
        low, high = range_parts
        low_quantity = _split_single(low)
        high_quantity = _split_single(high)
        unit = high_quantity.unit or low_quantity.unit
        unit_raw = high_quantity.unit_raw or low_quantity.unit_raw
        if low_quantity.values and high_quantity.values:
            return Quantity(
                qualifier="range",
                values=[low_quantity.values[0], high_quantity.values[0]],
                unit=normalize_unit_text(unit),
                unit_raw=unit_raw,
            )

    single = _split_single(body)
    single.qualifier = qualifier
    return single


def _split_range(body: str) -> tuple[str, str] | None:
    for separator in ("–", "—"):
        if separator in body:
            low, _, high = body.partition(separator)
            return low.strip(), high.strip()
    # ハイフンは両側が数値として読めるときだけ範囲とみなす（"-40 °C" を守る）。
    for match in re.finditer(r"-", body):
        index = match.start()
        if index == 0 or index == len(body) - 1:
            continue
        low, high = body[:index].strip(), body[index + 1 :].strip()
        if not (_NUMBER_RE.match(low) and _LEADING_NUMBER_RE.match(high)):
            continue
        # CAS 番号（7440-50-8）のような識別子を範囲と誤認しない。
        high_quantity = _split_single(high)
        if high_quantity.unit and not looks_like_unit(high_quantity.unit):
            continue
        return low, high
    return None


def _split_single(text: str) -> Quantity:
    match = _LEADING_NUMBER_RE.match(text)
    if not match:
        return Quantity(qualifier="exact", values=[], unit=None, unit_raw=None)
    value_text = match.group(0).replace(",", "")
    rest = text[match.end() :].strip()
    unit_raw = rest or None
    return Quantity(
        qualifier="exact",
        values=[value_text],
        unit=normalize_unit_text(rest) if rest else None,
        unit_raw=unit_raw,
    )


def measured_text(quantity: Quantity) -> str:
    """`unit normalize` に渡す測定値テキストを作る。"""
    values = quantity.values
    if not values:
        return ""
    if quantity.qualifier == "range" and len(values) == 2:
        body = f"{values[0]}–{values[1]}"
    else:
        body = values[0]
    unit = quantity.unit
    return f"{body} {unit}".strip() if unit else body


def extract_parentheticals(text: str) -> tuple[str, list[Condition], list[str]]:
    """括弧書きを条件と代替単位に分ける。

    ``"(at 20 °C)"`` は温度条件、``"(1084.62 °C, 1984.32 °F)"`` は別単位の
    併記として note に回す（数値を置き換えたり混ぜたりしない）。
    """
    main = text
    conditions: list[Condition] = []
    notes: list[str] = []
    for match in _PAREN_RE.finditer(text):
        inner = match.group(1).strip()
        prefix = text[: match.start()].rstrip()
        if prefix.endswith(("/", "*")):
            # ``W/(m*K)`` の括弧は単位式の一部なので条件として扱わない。
            continue
        main = main.replace(match.group(0), " ")
        if not inner:
            continue
        lowered = inner.lower()
        if looks_like_unit(inner) and any(op in inner for op in ("*", "/", "^", "°")):
            notes.append(f"unit fragment in parentheses: ({inner})")
        elif lowered.startswith("at "):
            rest = inner[3:].strip()
            temp_match = _TEMP_RE.match(rest)
            if temp_match:
                conditions.append(
                    Condition(
                        name="temperature",
                        quantity=Quantity(
                            qualifier="exact",
                            values=[temp_match.group("value")],
                            unit=normalize_unit_text(temp_match.group("unit")),
                            unit_raw=temp_match.group("unit"),
                        ),
                        text=inner,
                    )
                )
            else:
                conditions.append(Condition(name="temperature", text=inner))
        elif _contains_measurement(inner):
            notes.append(f"alternate value in parentheses: ({inner})")
        else:
            conditions.append(Condition(name="reference", text=inner))
    return re.sub(r"\s+", " ", main).strip(), conditions, notes


def _contains_measurement(text: str) -> bool:
    return bool(_LEADING_NUMBER_RE.match(text.strip()))
