"""テスト共通のフィクスチャ（ネットワークを使わない）。"""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

import pytest

from matkit.config import Settings
from matkit.models import License, MaterialInfo, RawRecord, utc_now
from matkit.store import Store, sha256_bytes
from tests.helpers import record_factory

FIXTURE_RAW = Path(__file__).parent / "fixtures" / "raw"
WIKIPEDIA_COPPER_GZ = FIXTURE_RAW / "wikipedia_copper_2026-12-05.html.gz"
WIKIPEDIA_COPPER_SHA = "b26395e10c545cf4d0f924dc0d65decda93a24f8f3d6cc7ff33cdc4a91760205"


def load_wikipedia_copper() -> bytes:
    """保存済み原本を展開して返す（ハッシュが変わっていたら失敗させる）。"""
    data = gzip.decompress(WIKIPEDIA_COPPER_GZ.read_bytes())
    assert sha256_bytes(data) == WIKIPEDIA_COPPER_SHA, "fixture raw bytes changed"
    return data


@pytest.fixture()
def wikipedia_copper_bytes() -> bytes:
    return load_wikipedia_copper()


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(store_root=tmp_path / ".matkit")


@pytest.fixture()
def store(settings: Settings) -> Store:
    return settings.store


@pytest.fixture()
def wiki_raw(store: Store) -> RawRecord:
    """Wikipedia の保存済み原本をストアへ入れる（fetch は行わない）。"""
    data = load_wikipedia_copper()
    record = RawRecord(
        raw_id="",
        sha256=sha256_bytes(data),
        path="",
        byte_size=len(data),
        content_type="text/html; charset=UTF-8",
        source_id="wikipedia",
        source_label="Wikipedia (English)",
        record="Copper",
        url="https://en.wikipedia.org/wiki/Copper",
        retrieved_at=utc_now(),
        http_status=200,
        license=License(
            id="CC-BY-SA-4.0",
            url="https://creativecommons.org/licenses/by-sa/4.0/",
            attribution="Wikipedia contributors",
            redistribution="allowed-with-attribution",
        ),
        material_key="copper",
        material_hint="Copper",
    )
    saved, _ = store.save_raw(data, record, ext=".html")
    return saved


@pytest.fixture()
def csv_path() -> Path:
    return FIXTURE_RAW / "copper_props.csv"


@pytest.fixture()
def html_table_path() -> Path:
    return FIXTURE_RAW / "copper_table.html"


@pytest.fixture()
def make_record():
    return record_factory


@pytest.fixture()
def copper_material() -> MaterialInfo:
    return MaterialInfo(name="Copper", key="copper", aliases=["Cu"], symbol="Cu")


def pytest_report_header(config):  # pragma: no cover - pytest hook
    return "matkit tests run offline against tests/fixtures/raw"


def copy_fixture(tmp_path: Path, name: str) -> Path:
    target = tmp_path / name
    shutil.copy(FIXTURE_RAW / name, target)
    return target


__all__ = [
    "FIXTURE_RAW",
    "WIKIPEDIA_COPPER_GZ",
    "WIKIPEDIA_COPPER_SHA",
    "copy_fixture",
    "load_wikipedia_copper",
]


def pytest_configure(config):  # pragma: no cover - 登録のみ
    config.addinivalue_line("markers", "integration: network access is required")
