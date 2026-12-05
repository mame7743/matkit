#!/usr/bin/env python3
"""夜間バッチ: ストア内の全プロファイルを Run で回し、朝確認用のダイジェストを書く。

`docs/12` の A0/A1 にある機能だけで動く（LLM なし・既定でネットワークなし）。
**承認はしない**。結果案の確認は朝、`matkit qt` の承認インボックスで人が行う。

    uv run python scripts/nightly_run.py --store .demo
    uv run python scripts/nightly_run.py --store .demo --network adopted-only --budget 2

前提と制約:

- 収集（新しい資料の取得）はまだ自動化できない。現在の scripted は保存済みの原本と
  文書だけを対象にする（`fetch` ステップは未実装）。夜間バッチが行うのは
  「抽出・評価・正規化・検査・報告案の作り直し」。
- 実行はストア単位で 1 つに制限する（`<store>/.nightly.lock`）。
- 同じ分に 2 回走らせた場合に備えて、既存の Run ID はスキップする。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

from matkit.agent import RunEngine
from matkit.agent.scripted import run as run_scripted
from matkit.config import Settings
from matkit.errors import MatkitError
from matkit.profiles import StudyProfile


def load_profiles(store) -> list[str]:
    ids = []
    for path in sorted(store.studies_dir.glob("*/profile.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            ids.append(StudyProfile.model_validate(payload).profile_id)
        except (OSError, ValueError):
            print(f"skip invalid profile: {path}", file=sys.stderr)
    return ids


def summarize(report_path: Path | None) -> str:
    if report_path is None or not report_path.exists():
        return "— | — | —"
    try:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "— | — | —"
    rows = payload.get("summary", {}).get("requirements", [])
    values = sum(int(row.get("values") or 0) for row in rows)
    empty = ", ".join(row["property"] for row in rows if not row.get("values")) or "—"
    return f"{len(rows)} | {values} | {empty}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=Path(".demo"), help="対象ストア")
    parser.add_argument(
        "--network", choices=("deny", "adopted-only"), default="deny", help="ネットワーク方針"
    )
    parser.add_argument("--budget", type=int, default=0, help="Run あたりの取得上限")
    parser.add_argument(
        "--report-approval",
        choices=("auto", "human"),
        default="human",
        help="結果案の確認待ちにするか（既定は朝の確認）",
    )
    parser.add_argument("--only", action="append", default=[], help="対象プロファイル（複数可）")
    args = parser.parse_args()

    settings = Settings(store_root=args.store, offline=args.network == "deny")
    store = settings.store
    if not store.runs_dir.parent.exists():
        print(f"store not found: {args.store}", file=sys.stderr)
        return 3

    lock = args.store / ".nightly.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        print(f"another nightly run is in progress ({lock})", file=sys.stderr)
        return 1

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    log_dir = args.store / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    digest = log_dir / f"nightly-{stamp}.md"

    profiles = args.only or load_profiles(store)
    rows: list[tuple[str, str, str, str, str]] = []
    failures = 0
    try:
        for profile_id in profiles:
            run_id = f"nightly-{stamp}-{profile_id}"[:80]
            if store.run_path(run_id).exists():
                rows.append((profile_id, run_id, "skipped", "— | — | —", "既存の Run"))
                continue
            try:
                engine = RunEngine.create(
                    settings,
                    profile_id=profile_id,
                    network="deny" if args.network == "deny" else "adopted_only",
                    budget_fetches=args.budget,
                    report_approval=args.report_approval,
                    run_id=run_id,
                )
                run_scripted(engine)
                status = engine.run.status
                report = engine.run.artifacts.get("json")
                note = (engine.run.error or {}).get("code", "")
            except MatkitError as exc:
                status, report, note = "error", None, exc.code
            if status in {"failed", "aborted", "error"}:
                failures += 1
            rows.append(
                (
                    profile_id,
                    run_id,
                    status,
                    summarize(Path(report) if report else None),
                    note or "—",
                )
            )
            print(f"{profile_id:<24} {status:<14} {note or ''}")

        lines = [
            f"# 夜間バッチ {stamp}",
            "",
            f"- store: `{args.store}`",
            f"- network: {args.network} / budget: {args.budget}",
            f"- 結果案の確認: {args.report_approval}",
            "",
            "| profile | run | status | 要求 | 値 | 値が無い物性 | 備考 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for profile_id, run_id, status, summary, note in rows:
            lines.append(f"| {profile_id} | {run_id} | {status} | {summary} | {note} |")
        lines += [
            "",
            f"朝の確認: `uv run matkit qt --store {args.store}` で承認待ちを確認する。",
            "",
            "注意: このバッチは収集（新しい資料の取得）を行わない。抽出済みの値を"
            "評価・正規化・検査し直し、報告案を作るところまで。Coverage は未実装。",
            "",
        ]
        digest.write_text("\n".join(lines), encoding="utf-8")
        print(f"\ndigest: {digest}")
        return 1 if failures else 0
    finally:
        shutil.rmtree(lock, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
