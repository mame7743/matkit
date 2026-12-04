"""ストア（内容アドレス・メタデータ・読み出し）のテスト。"""

from __future__ import annotations

from pathlib import Path

import pytest

from matkit.errors import DataError
from matkit.models import License, RawRecord, utc_now
from matkit.store import Store, dump_json, ext_for_content_type, load_json, sha256_bytes, slugify
from tests.conftest import load_wikipedia_copper


def _record(data: bytes, url: str = "https://example.invalid/a.html") -> RawRecord:
    return RawRecord(
        raw_id="",
        sha256=sha256_bytes(data),
        path="",
        byte_size=len(data),
        content_type="text/html",
        source_id="file",
        source_label="Local file",
        url=url,
        retrieved_at=utc_now(),
        license=License(id="CC0-1.0"),
    )


def test_save_raw_is_content_addressed(tmp_path: Path) -> None:
    store = Store(tmp_path)
    data = b"<html>copper</html>"
    record, created = store.save_raw(data, _record(data), ext=".html")
    assert created is True
    assert record.raw_id == "raw-" + sha256_bytes(data)[:16]
    assert record.path == f"raw/{record.raw_id}.html"
    assert (tmp_path / record.path).read_bytes() == data
    assert (tmp_path / "raw" / f"{record.raw_id}.meta.json").exists()

    again, created_again = store.save_raw(data, _record(data), ext=".html")
    assert created_again is False
    assert again.raw_id == record.raw_id


def test_save_raw_rejects_hash_mismatch(tmp_path: Path) -> None:
    store = Store(tmp_path)
    record = _record(b"original")
    with pytest.raises(DataError, match="sha256 mismatch"):
        store.save_raw(b"different", record, ext=".html")


def test_read_raw_bytes_verifies_the_hash(tmp_path: Path) -> None:
    store = Store(tmp_path)
    data = b"<html>x</html>"
    record, _ = store.save_raw(data, _record(data), ext=".html")
    assert store.read_raw_bytes(record) == data
    (tmp_path / record.path).write_bytes(b"tampered")
    with pytest.raises(DataError, match="modified"):
        store.read_raw_bytes(record)


def test_find_raw_accepts_prefixes_and_rejects_ambiguity(tmp_path: Path) -> None:
    store = Store(tmp_path)
    data = b"<html>copper</html>"
    record, _ = store.save_raw(data, _record(data), ext=".html")
    assert store.find_raw(record.raw_id).raw_id == record.raw_id
    assert store.find_raw(record.sha256).raw_id == record.raw_id
    assert store.find_raw(record.raw_id[:10]).raw_id == record.raw_id
    with pytest.raises(DataError):
        store.find_raw("raw-does-not-exist")


def test_find_raw_by_url_returns_the_newest(tmp_path: Path) -> None:
    store = Store(tmp_path)
    first = _record(b"a", url="https://example.invalid/x")
    store.save_raw(b"a", first, ext=".html")
    second = _record(b"b", url="https://example.invalid/x")
    second.retrieved_at = utc_now().replace(year=2030)
    store.save_raw(b"b", second, ext=".html")
    found = store.find_raw_by_url("https://example.invalid/x")
    assert found is not None
    assert found.sha256 == second.sha256


def test_stored_wikipedia_fixture_roundtrip(tmp_path: Path) -> None:
    data = load_wikipedia_copper()
    store = Store(tmp_path)
    record, created = store.save_raw(
        data, _record(data, url="https://en.wikipedia.org/wiki/Copper"), ext=".html"
    )
    assert created is True
    assert len(store.list_raws()) == 1
    assert store.read_raw_bytes(record) == data


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        ("text/html; charset=UTF-8", ".html"),
        ("text/csv", ".csv"),
        ("application/pdf", ".pdf"),
        (None, ".bin"),
    ],
)
def test_ext_for_content_type(content_type: str | None, expected: str) -> None:
    assert ext_for_content_type(content_type) == expected


def test_slugify() -> None:
    assert slugify("Copper") == "copper"
    assert slugify("OFHC Copper (C10100)") == "ofhc-copper-c10100"
    assert slugify("銅").startswith("m-")


def test_dump_json_serializes_datetimes() -> None:
    text = dump_json({"at": utc_now()})
    assert text.endswith("\n")
    assert 'Z"' in text or "+00:00" in text


def test_load_json_reports_broken_files(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text("{not json")
    with pytest.raises(DataError, match="invalid JSON"):
        load_json(path)
    with pytest.raises(DataError, match="file not found"):
        load_json(tmp_path / "missing.json")
