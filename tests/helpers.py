"""テスト用のデータ組み立て。"""

from __future__ import annotations

from matkit.models import (
    License,
    Locator,
    PropertyRecord,
    Provenance,
    Quantity,
    utc_now,
)

#: `unit properties --json` の一部を固定した表（`unit` 無しで check を試すため）。
UNIT_PROPERTY_TABLE = {
    "density": {"key": "density", "name": "density", "dimension": "L^-3*M", "unit": "kg/m^3"},
    "youngs_modulus": {
        "key": "youngs_modulus",
        "name": "Young's modulus",
        "dimension": "L^-1*M*T^-2",
        "unit": "Pa",
    },
    "poisson_ratio": {
        "key": "poisson_ratio",
        "name": "Poisson's ratio",
        "dimension": "1",
        "unit": "1",
    },
    "thermal_conductivity": {
        "key": "thermal_conductivity",
        "name": "thermal conductivity",
        "dimension": "L^-1*M*T^-3",
        "unit": "W/(m*K)",
    },
}


def record_factory(
    *,
    property_key: str | None = "density",
    values: list[str] | None = None,
    unit: str | None = "g/cm^3",
    name_raw: str = "Density",
    with_provenance: bool = True,
    license_id: str = "CC-BY-SA-4.0",
    conditions: list | None = None,
) -> PropertyRecord:
    """検証テスト用の最小レコード。"""
    provenance = Provenance(
        raw_id="raw-0000000000000000" if with_provenance else "",
        raw_sha256="0" * 64 if with_provenance else "",
        source_id="wikipedia" if with_provenance else "",
        url="https://example.invalid/m" if with_provenance else None,
        record="Copper" if with_provenance else None,
        retrieved_at=utc_now(),
        license=License(id=license_id),
        extractor="test/0.0.0" if with_provenance else "",
        locator=Locator(kind="manual", detail={"row": 1}, excerpt="x")
        if with_provenance
        else Locator(kind="manual"),
    )
    return PropertyRecord(
        id="copper:density:0000:01",
        property=property_key,
        name_raw=name_raw,
        value=Quantity(values=values if values is not None else ["8.96"], unit=unit, unit_raw=unit),
        raw_text=f"{' '.join(values or ['8.96'])} {unit or ''}".strip(),
        conditions=conditions or [],
        provenance=provenance,
    )
