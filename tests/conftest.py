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
NIST_COPPER_GZ = FIXTURE_RAW / "nist_ohfc_copper_2026-12-05.html.gz"
NIST_COPPER_SHA = "3b7362f6a176e9aab0cc01de4454cb2df14de58eb0225cf039b1309128dc9630"
NIST_COPPER_URL = "https://trc.nist.gov/cryogenics/materials/OFHC%20Copper/OFHC_Copper_rev1.htm"
NIST_SS304_GZ = FIXTURE_RAW / "nist_304_stainless_2026-12-05.html.gz"
NIST_SS304_SHA = "7e9a62b3c88484feb99c180ba8f328b5262143aaa8f691b4dfe0f916f6792fca"
NIST_SS304_URL = "https://trc.nist.gov/cryogenics/materials/304Stainless/304Stainless_rev.htm"


def load_fixture(path, expected_sha: str) -> bytes:
    """保存済み原本を展開して返す（ハッシュが変わっていたら失敗させる）。"""
    data = gzip.decompress(path.read_bytes())
    assert sha256_bytes(data) == expected_sha, f"fixture raw bytes changed: {path.name}"
    return data


def load_wikipedia_copper() -> bytes:
    return load_fixture(WIKIPEDIA_COPPER_GZ, WIKIPEDIA_COPPER_SHA)


def load_nist_copper() -> bytes:
    return load_fixture(NIST_COPPER_GZ, NIST_COPPER_SHA)


def load_nist_ss304() -> bytes:
    return load_fixture(NIST_SS304_GZ, NIST_SS304_SHA)


def store_raw(store, data: bytes, **overrides) -> RawRecord:
    """任意の原本をストアへ入れる（fetch を通さない）。"""
    fields = {
        "source_id": "file",
        "source_label": "Local file",
        "retrieved_at": utc_now(),
        "license": License(id="unknown"),
    }
    fields.update(overrides)
    record = RawRecord(
        raw_id="",
        sha256=sha256_bytes(data),
        path="",
        byte_size=len(data),
        content_type=fields.pop("content_type", "text/html"),
        **fields,
    )
    saved, _ = store.save_raw(data, record, ext=".html")
    return saved


@pytest.fixture()
def nist_copper_raw(store) -> RawRecord:
    return store_raw(
        store,
        load_nist_copper(),
        source_id="nist_trc",
        source_label="NIST Cryogenic Technologies (TRC)",
        record="OFHC Copper (UNS C10100/C10200)",
        url=NIST_COPPER_URL,
        material_key="copper",
        material_hint="Copper",
        license=License(
            id="public-domain-us-government",
            attribution="NIST Cryogenic Technologies (TRC)",
            redistribution="allowed",
        ),
    )


@pytest.fixture()
def nist_ss304_raw(store) -> RawRecord:
    return store_raw(
        store,
        load_nist_ss304(),
        source_id="nist_trc",
        source_label="NIST Cryogenic Technologies (TRC)",
        record="304 Stainless (UNS S30400)",
        url=NIST_SS304_URL,
        material_key="stainless-304",
        material_hint="304 Stainless Steel",
        license=License(
            id="public-domain-us-government",
            attribution="NIST Cryogenic Technologies (TRC)",
            redistribution="allowed",
        ),
    )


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
    "NIST_COPPER_GZ",
    "NIST_COPPER_SHA",
    "NIST_COPPER_URL",
    "NIST_SS304_GZ",
    "NIST_SS304_SHA",
    "NIST_SS304_URL",
    "WIKIPEDIA_COPPER_GZ",
    "WIKIPEDIA_COPPER_SHA",
    "copy_fixture",
    "load_fixture",
    "load_nist_copper",
    "load_nist_ss304",
    "load_wikipedia_copper",
    "store_raw",
]


def pytest_configure(config):  # pragma: no cover - 登録のみ
    config.addinivalue_line("markers", "integration: network access is required")
