"""取得イベントの記録（内容の識別と取得の識別を分ける）。ネットワークは使わない。"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from matkit.acquisitions import list_acquisitions, record_acquisition
from matkit.cli import app
from matkit.config import Settings
from matkit.errors import EXIT_OK, DataError
from matkit.models import License, RawRecord, utc_now
from matkit.store import sha256_bytes

from .conftest import FIXTURE_RAW

runner = CliRunner()


def _store(tmp_path: Path, data: bytes = b"material,value\ncopper,8.96\n") -> Settings:
    settings = Settings(store_root=tmp_path / "store", offline=True)
    settings.store.ensure()
    record = RawRecord(
        raw_id="",
        sha256=sha256_bytes(data),
        path="",
        byte_size=len(data),
        content_type="text/csv",
        source_id="file",
        source_label="Local file",
        url=str(FIXTURE_RAW / "copper_props.csv"),
        retrieved_at=utc_now(),
        license=License(id="unknown"),
        material_key="copper",
    )
    settings.store.save_raw(data, record, ext=".csv")
    return settings


def _record(settings: Settings) -> RawRecord:
    return settings.store.list_raws()[0]


def test_same_bytes_from_two_events_share_raw_id_but_not_acquisition_id(
    tmp_path: Path,
) -> None:
    settings = _store(tmp_path)
    first = _record(settings)
    record_acquisition(settings, first, access_method="local_file")

    later = first.model_copy(update={"retrieved_at": first.retrieved_at + timedelta(days=1)})
    record_acquisition(settings, later, access_method="network")

    items = list_acquisitions(settings)
    assert len(items) == 2
    assert {item.raw_id for item in items} == {first.raw_id}
    assert len({item.acquisition_id for item in items}) == 2
    assert [item.access_method for item in items] == ["local_file", "network"]


def test_identical_acquisition_is_not_duplicated(tmp_path: Path) -> None:
    settings = _store(tmp_path)
    record = _record(settings)
    record_acquisition(settings, record, access_method="local_file")
    record_acquisition(settings, record, access_method="local_file")
    assert len(list_acquisitions(settings)) == 1


def test_acquisitions_are_listed_per_raw(tmp_path: Path) -> None:
    settings = _store(tmp_path)
    record = _record(settings)
    record_acquisition(settings, record, access_method="local_file")
    assert len(list_acquisitions(settings, raw_id=record.raw_id)) == 1
    assert list_acquisitions(settings, raw_id="raw-0000000000000000") == []


def test_acquisition_keeps_the_license_of_the_event(tmp_path: Path) -> None:
    settings = _store(tmp_path)
    record = _record(settings)
    restricted = record.model_copy(
        update={
            "license": License(id="vendor-terms", redistribution="restricted"),
            "retrieved_at": record.retrieved_at + timedelta(hours=1),
        }
    )
    record_acquisition(settings, record, access_method="local_file")
    record_acquisition(settings, restricted, access_method="network")
    items = list_acquisitions(settings)
    assert [item.license.id for item in items] == ["unknown", "vendor-terms"]
    assert [item.license.redistribution for item in items] == ["unknown", "restricted"]


def test_broken_acquisition_file_is_reported(tmp_path: Path) -> None:
    settings = _store(tmp_path)
    record = _record(settings)
    record_acquisition(settings, record, access_method="local_file")
    path = settings.store.acquisitions_dir / f"{record.raw_id}.jsonl"
    path.write_text(path.read_text() + "{not json}\n")
    with pytest.raises(DataError) as excinfo:
        list_acquisitions(settings)
    assert "取得記録として読めない" in excinfo.value.message


def test_cli_extract_records_a_local_acquisition(tmp_path: Path) -> None:
    settings = Settings(store_root=tmp_path / "store", offline=True)
    result = runner.invoke(
        app,
        [
            "extract",
            str(FIXTURE_RAW / "copper_props.csv"),
            "--material",
            "Cu",
            "--store",
            str(settings.store_root),
            "--json",
        ],
    )
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    assert payload["ok"] is True

    result = runner.invoke(app, ["acquisitions", "--store", str(settings.store_root), "--json"])
    assert result.exit_code == EXIT_OK
    payload = json.loads(result.stdout)
    items = payload["data"]["acquisitions"]
    assert len(items) == 1
    assert items[0]["access_method"] == "local_file"
    assert items[0]["source_id"] == "file"
    assert items[0]["sha256"]


def test_cli_acquisitions_without_records(tmp_path: Path) -> None:
    settings = Settings(store_root=tmp_path / "store", offline=True)
    result = runner.invoke(app, ["acquisitions", "--store", str(settings.store_root)])
    assert result.exit_code == EXIT_OK
    assert "取得の記録は無い" in result.stdout
