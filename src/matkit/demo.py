"""GUI を試すためのデモ用ストアを作る（ネットワークを使わない）。

`tests/fixtures/raw/` の保存済み原本だけを使い、3 つの材料文書と 1 つの調査
プロファイルを出力する。原本のハッシュを照合するので、フィクスチャが差し替わって
いれば失敗する。

    wikipedia copper  常温の物性値（未対応の行と warning を含む）
    nist copper       低温物性の曲線フィット → 300 K / 77.35 K で評価した導出値
    nist 304 鋼       評価できない式（区分多項式）を含む資料の扱い
    local csv         手元 CSV の取り込み（未対応キーと warning を含む）

使い方::

    uv run python -m matkit.demo --out .demo
    uv run matkit qt --store .demo

`unit` が無い環境では正規化・評価を飛ばし、抽出結果だけを保存する
（その旨を標準エラーに出す。`check` は正規化前なので error になる）。
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from matkit import __version__
from matkit.config import Settings
from matkit.correlate import evaluate_document
from matkit.documents import (
    document_from_extraction,
    material_from_raw,
    save_document,
)
from matkit.errors import MatkitError, ToolError
from matkit.extract import extract
from matkit.models import License, RawRecord, utc_now
from matkit.normalize import normalize_document
from matkit.profiles import (
    Requirement,
    StudyMaterial,
    StudyProfile,
    TemperatureRequirement,
)
from matkit.store import sha256_bytes
from matkit.unit_cli import UnitBridge
from matkit.validate import check_document


def _fixture_dir() -> Path:
    """保存済み原本の場所（リポジトリ内の `tests/fixtures/raw`）。"""
    candidates = [
        Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "raw",
        Path.cwd() / "tests" / "fixtures" / "raw",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise SystemExit(
        "tests/fixtures/raw が見つからない。リポジトリのルートで実行する"
        "（uv run python -m matkit.demo）"
    )


@dataclass(frozen=True)
class DemoSource:
    """1 資料分の入力。ハッシュは保存済み原本の同一性確認に使う。"""

    key: str
    material_key: str
    fixture: str
    sha256: str
    source_id: str
    source_label: str
    url: str
    record: str
    license_id: str
    attribution: str
    redistribution: str
    content_type: str
    ext: str
    temperatures: tuple[str, ...] = ()


DEMO_SOURCES = (
    DemoSource(
        key="copper-wikipedia",
        material_key="copper",
        fixture="wikipedia_copper_2026-12-05.html.gz",
        sha256="b26395e10c545cf4d0f924dc0d65decda93a24f8f3d6cc7ff33cdc4a91760205",
        source_id="wikipedia",
        source_label="Wikipedia (English)",
        url="https://en.wikipedia.org/wiki/Copper",
        record="Copper",
        license_id="CC-BY-SA-4.0",
        attribution="Wikipedia contributors",
        redistribution="allowed-with-attribution",
        content_type="text/html; charset=UTF-8",
        ext=".html",
    ),
    DemoSource(
        key="copper-nist",
        material_key="copper",
        fixture="nist_ohfc_copper_2026-12-05.html.gz",
        sha256="3b7362f6a176e9aab0cc01de4454cb2df14de58eb0225cf039b1309128dc9630",
        source_id="nist_trc",
        source_label="NIST Cryogenic Technologies (TRC)",
        url="https://trc.nist.gov/cryogenics/materials/OFHC%20Copper/OFHC_Copper_rev1.htm",
        record="OFHC Copper (UNS C10100/C10200)",
        license_id="public-domain-us-government",
        attribution="NIST Cryogenic Technologies (TRC)",
        redistribution="allowed",
        content_type="text/html",
        ext=".html",
        temperatures=("300", "77.35"),
    ),
    DemoSource(
        key="stainless-304-nist",
        material_key="stainless-304",
        fixture="nist_304_stainless_2026-12-05.html.gz",
        sha256="7e9a62b3c88484feb99c180ba8f328b5262143aaa8f691b4dfe0f916f6792fca",
        source_id="nist_trc",
        source_label="NIST Cryogenic Technologies (TRC)",
        url="https://trc.nist.gov/cryogenics/materials/304Stainless/304Stainless_rev.htm",
        record="304 Stainless (UNS S30400)",
        license_id="public-domain-us-government",
        attribution="NIST Cryogenic Technologies (TRC)",
        redistribution="allowed",
        content_type="text/html",
        ext=".html",
        temperatures=("300",),
    ),
    DemoSource(
        key="copper-local-csv",
        material_key="copper",
        fixture="copper_props.csv",
        sha256="",
        source_id="file",
        source_label="Local file (synthetic demo rows)",
        url="./tests/fixtures/raw/copper_props.csv",
        record="Copper",
        license_id="unknown",
        attribution="",
        redistribution="unknown",
        content_type="text/csv",
        ext=".csv",
    ),
)

DEMO_PROFILE = StudyProfile(
    profile_id="copper-study",
    revision=1,
    title="銅の調査（デモ）",
    material=StudyMaterial(key="copper", standard="UNS", grade="C10100"),
    requirements=[
        Requirement(
            property="density",
            allowed_value_basis=["measured"],
            note="常温の実測値",
        ),
        Requirement(
            property="youngs_modulus",
            temperature=TemperatureRequirement(kind="point", value="20", unit="°C"),
            allowed_value_basis=["measured"],
        ),
        Requirement(
            property="thermal_conductivity",
            temperature=TemperatureRequirement(kind="range", low="77.35", high="300", unit="K"),
            allowed_value_basis=["measured", "calculated"],
            note="低温から常温。相関式の評価値は計算値として扱う",
        ),
        Requirement(
            property="specific_heat",
            temperature=TemperatureRequirement(kind="point", value="300", unit="K"),
            allowed_value_basis=["measured", "calculated"],
        ),
    ],
)


DEMO_SOURCES_304_PROFILE = StudyProfile(
    profile_id="stainless-304-study",
    revision=1,
    title="304 鋼の調査（デモ）",
    material=StudyMaterial(key="stainless-304", standard="UNS", grade="S30400"),
    requirements=[
        Requirement(
            property="thermal_conductivity",
            temperature=TemperatureRequirement(kind="point", value="300", unit="K"),
            allowed_value_basis=["measured", "calculated"],
        ),
        Requirement(
            property="youngs_modulus",
            temperature=TemperatureRequirement(kind="point", value="300", unit="K"),
            allowed_value_basis=["measured"],
            note="資料は区分多項式のみ。matkit は評価しない（未評価として残る）",
        ),
    ],
)


def _read_fixture(source: DemoSource) -> bytes:
    path = _fixture_dir() / source.fixture
    data = path.read_bytes()
    if source.fixture.endswith(".gz"):
        data = gzip.decompress(data)
    expected = source.sha256 or sha256_bytes(data)
    actual = sha256_bytes(data)
    if actual != expected:
        raise SystemExit(
            f"{source.fixture}: sha256 mismatch\n  expected {expected}\n  actual   {actual}"
        )
    return data


def _store_raw(settings: Settings, source: DemoSource, data: bytes) -> RawRecord:
    record = RawRecord(
        raw_id="",
        sha256=sha256_bytes(data),
        path="",
        byte_size=len(data),
        content_type=source.content_type,
        source_id=source.source_id,
        source_label=source.source_label,
        record=source.record,
        url=source.url,
        retrieved_at=utc_now(),
        http_status=None if source.source_id == "file" else 200,
        license=License(
            id=source.license_id,
            attribution=source.attribution or None,
            redistribution=source.redistribution,  # type: ignore[arg-type]
        ),
        material_key=source.material_key,
        material_hint=source.material_key.replace("-", " ").title(),
    )
    saved, created = settings.store.save_raw(data, record, ext=source.ext)
    print(f"  raw  : {saved.raw_id} ({'new' if created else 'reused'}) {source.fixture}")
    return saved


def build(out: Path, *, verbose: bool = True) -> dict[str, object]:
    """デモストアを組み立て、作った文書とプロファイルを返す。"""
    settings = Settings(store_root=out, offline=True)
    out.mkdir(parents=True, exist_ok=True)

    bridge: UnitBridge | None = None
    try:
        bridge = UnitBridge.discover()
        bridge.probe()
    except ToolError as exc:
        print(f"! unit を利用できない: {exc.message}", file=sys.stderr)
        print("  正規化・相関式の評価を飛ばします。GUI の閲覧はそのまま試せます。", file=sys.stderr)

    documents = []
    for source in DEMO_SOURCES:
        if verbose:
            print(f"[{source.key}]")
        data = _read_fixture(source)
        raw = _store_raw(settings, source, data)
        material = material_from_raw(raw)
        outcome = extract(raw, data, material)
        document = document_from_extraction(raw, outcome, material)

        if source.temperatures and bridge is not None:
            added, messages = evaluate_document(
                document, bridge, temperatures=list(source.temperatures)
            )
            document.properties.extend(added)
            document.notes.append(
                f"evaluated {len(added)} value(s) at {', '.join(source.temperatures)} K"
            )
            for message in messages:
                document.notes.append(f"not evaluated: {message}")
            if verbose:
                print(f"  eval : {len(added)} values at {', '.join(source.temperatures)} K")

        if bridge is not None:
            normalize_document(document, bridge)
            check_document(document, bridge.property_table())

        path = settings.store.documents_dir / f"{source.key}.json"
        save_document(document, path)
        documents.append(document)
        report = document.report
        summary = f"{report.errors} error / {report.warnings} warning" if report else "未検証"
        if verbose:
            print(
                f"  doc  : {path.relative_to(out)} "
                f"({len(document.properties)} properties, "
                f"{len(document.correlations)} correlations, {summary})"
            )

    profile_path = settings.store.save_profile(DEMO_PROFILE.model_dump(mode="json"))
    second_profile = settings.store.save_profile(DEMO_SOURCES_304_PROFILE.model_dump(mode="json"))
    if verbose:
        print(f"[profile]\n  file : {profile_path.relative_to(out)} (revision 1)")
        print(f"  file : {second_profile.relative_to(out)} (revision 1)")

    return {
        "store": str(out),
        "documents": [str(settings.store.documents_dir)],
        "profiles": [str(profile_path), str(second_profile)],
        "count": len(documents),
        "generator": __version__,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(".demo"),
        help="デモストアの出力先（既定 .demo。既存ファイルは上書きされる）",
    )
    parser.add_argument("--json", action="store_true", help="結果を JSON で出す")
    args = parser.parse_args()

    try:
        result = build(args.out, verbose=not args.json)
    except MatkitError as exc:
        print(f"matkit: {exc.message}", file=sys.stderr)
        return 3 if exc.code == "invalid_data" else 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        # 1 行 1 コマンドで出す（コピーしてそのまま実行できるようにする）
        print("\n次に実行する（どちらか 1 つ）:")
        print(f"  uv run matkit qt --store {args.out}")
        print(f"  uv run matkit gui --store {args.out} --open")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
