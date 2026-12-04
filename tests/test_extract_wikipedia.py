"""Wikipedia の保存済み原本からの抽出（ネットワーク不要）。"""

from __future__ import annotations

from matkit.extract import extract
from matkit.models import MaterialInfo, RawRecord

COPPER = MaterialInfo(name="Copper", key="copper", aliases=["Cu"], symbol="Cu")


def _extract(wiki_raw: RawRecord, data: bytes):
    return extract(wiki_raw, data, COPPER)


def test_extracts_core_properties(wiki_raw: RawRecord, wikipedia_copper_bytes: bytes) -> None:
    outcome = _extract(wiki_raw, wikipedia_copper_bytes)
    by_key = {}
    for record in outcome.properties:
        by_key.setdefault(record.property, []).append(record)

    density = by_key["density"][0]
    assert density.name_raw.startswith("Density")
    assert density.value.values == ["8.935"]
    assert density.value.unit == "g/cm^3"
    assert density.provenance.locator.kind == "html-infobox-row"
    assert density.provenance.locator.detail["row"] > 0

    melting = by_key["melting_point"][0]
    assert melting.value.values == ["1357.77"]
    assert melting.value.unit == "K"
    # 併記された別単位は値として混ぜず、note に残す。
    assert any("alternate value" in note for note in melting.notes)

    expansion = by_key["thermal_expansion"][0]
    assert expansion.value.values == ["16.64e-6"]
    assert expansion.value.unit == "1/K"
    assert expansion.value.unit_raw == "/K"
    assert expansion.conditions[0].name == "temperature"

    conductivity = by_key["thermal_conductivity"][0]
    assert conductivity.value.values == ["401"]
    assert conductivity.value.unit == "W/(m*K)"

    poisson = by_key["poisson_ratio"][0]
    assert poisson.value.values == ["0.34"]

    youngs = by_key["youngs_modulus"][0]
    assert youngs.value.qualifier == "range"
    assert youngs.value.values == ["110", "128"]
    assert youngs.value.unit == "GPa"


def test_every_record_has_provenance(wiki_raw: RawRecord, wikipedia_copper_bytes: bytes) -> None:
    outcome = _extract(wiki_raw, wikipedia_copper_bytes)
    for record in outcome.properties:
        provenance = record.provenance
        assert provenance.raw_id == wiki_raw.raw_id
        assert provenance.raw_sha256 == wiki_raw.sha256
        assert provenance.source_id == "wikipedia"
        assert provenance.url == "https://en.wikipedia.org/wiki/Copper"
        assert provenance.extractor == outcome.extractor
        assert provenance.locator.excerpt
        assert provenance.license.id == "CC-BY-SA-4.0"


def test_unmapped_properties_are_kept_but_not_guessed(
    wiki_raw: RawRecord, wikipedia_copper_bytes: bytes
) -> None:
    outcome = _extract(wiki_raw, wikipedia_copper_bytes)
    unmapped = [record for record in outcome.properties if record.property is None]
    assert unmapped, "infobox has measurable rows without a canonical property key"
    for record in unmapped:
        assert record.normalized is None
        assert any("unmapped property" in note or "unit の物性表" in note for note in record.notes)


def test_non_property_rows_are_skipped(wiki_raw: RawRecord, wikipedia_copper_bytes: bytes) -> None:
    outcome = _extract(wiki_raw, wikipedia_copper_bytes)
    names = {record.name_raw for record in outcome.properties}
    # 原子番号・結晶構造・命名などは物性値ではないので抽出しない。
    assert not any(name.startswith("Atomic number") for name in names)
    assert not any(name.startswith("Naming") for name in names)
    assert any("skipped" in note for note in wiki_raw.notes)


def test_extraction_is_deterministic(wiki_raw: RawRecord, wikipedia_copper_bytes: bytes) -> None:
    first = _extract(wiki_raw, wikipedia_copper_bytes)
    second = _extract(wiki_raw, wikipedia_copper_bytes)
    assert [p.model_dump() for p in first.properties] == [p.model_dump() for p in second.properties]
