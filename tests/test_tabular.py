"""CSV と HTML テーブルからの抽出。"""

from __future__ import annotations

from pathlib import Path

from matkit.extract import extract
from matkit.extract.csv import decode_csv, guess_delimiter
from matkit.models import MaterialInfo, RawRecord, utc_now
from matkit.store import sha256_bytes

COPPER = MaterialInfo(name="Copper", key="copper", aliases=["Cu"], symbol="Cu")


def _import(path: Path, store) -> tuple[RawRecord, bytes]:
    data = path.read_bytes()
    suffix = path.suffix
    record = RawRecord(
        raw_id="",
        sha256=sha256_bytes(data),
        path="",
        byte_size=len(data),
        content_type="text/csv" if suffix == ".csv" else "text/html",
        source_id="file",
        source_label="Local file",
        record=path.name,
        url=str(path),
        retrieved_at=utc_now(),
        material_key="copper",
        material_hint="Copper",
    )
    saved, _ = store.save_raw(data, record, ext=suffix)
    return saved, data


def test_csv_rows_are_extracted(settings, csv_path: Path) -> None:
    record, data = _import(csv_path, settings.store)
    outcome = extract(record, data, COPPER)
    assert outcome.extractor.startswith("csv-table")
    by_key = {}
    for item in outcome.properties:
        by_key.setdefault(item.property, []).append(item)

    density = by_key["density"][0]
    assert density.value.values == ["8.96"]
    assert density.value.unit == "g/cm^3"
    assert density.provenance.locator.kind == "csv-row"
    assert density.provenance.locator.detail["row"] == 2

    youngs = by_key["youngs_modulus"][0]
    assert youngs.value.qualifier == "range"
    assert youngs.value.values == ["110", "128"]

    # unit 列が空の行はそのまま（推測で単位を補わない）。
    poisson = by_key["poisson_ratio"][0]
    assert poisson.value.unit is None
    assert poisson.value.values == ["0.34"]

    assert by_key["tensile_strength"][0].applicability["grade"] == "annealed"


def test_csv_unmapped_property_key_is_kept(settings, csv_path: Path) -> None:
    record, data = _import(csv_path, settings.store)
    outcome = extract(record, data, COPPER)
    unmapped = [item for item in outcome.properties if item.property is None]
    assert len(unmapped) == 1
    assert unmapped[0].name_raw == "heat_of_fusion"
    assert any("unmapped property" in note for note in unmapped[0].notes)


def test_html_table_rows_are_extracted(settings, html_table_path: Path) -> None:
    record, data = _import(html_table_path, settings.store)
    outcome = extract(record, data, COPPER)
    assert outcome.extractor.startswith("html")
    by_key = {}
    for item in outcome.properties:
        by_key.setdefault(item.property, []).append(item)

    density = by_key["density"][0]
    assert density.value.values == ["8.96"]
    assert density.value.unit == "g/cm^3"
    assert density.conditions[0].name == "temperature"
    assert density.provenance.locator.kind == "html-table-cell"

    expansion = by_key["thermal_expansion"][0]
    assert expansion.value.values == ["16.5e-6"]
    assert expansion.value.unit == "1/K"

    youngs = by_key["youngs_modulus"][0]
    assert youngs.value.qualifier == "gte"
    assert youngs.value.values == ["110"]

    poisson = by_key["poisson_ratio"][0]
    assert poisson.value.unit is None

    assert any(item.property is None for item in outcome.properties)


def test_csv_decoding_and_delimiter() -> None:
    assert decode_csv("\ufeffa,b\n1,2\n".encode()) == "a,b\n1,2\n"
    assert guess_delimiter("a;b;c\n1;2;3\n") == ";"
    assert guess_delimiter("a\tb\n1\t2\n") == "\t"
    assert guess_delimiter("a,b\n1,2\n") == ","


def test_csv_missing_columns_is_an_extraction_error(settings, tmp_path: Path) -> None:
    import pytest

    from matkit.errors import ExtractionError

    path = tmp_path / "broken.csv"
    path.write_text("name,val\nDensity,8.9\n")
    record, data = _import(path, settings.store)
    with pytest.raises(ExtractionError, match="missing required column"):
        extract(record, data, COPPER)
