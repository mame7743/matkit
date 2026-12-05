"""内蔵の決定論的エージェント（LLM なし）。

計 画は固定で、ツールの出力だけを見て次を決める。「足りない情報を推測しない」ため、
取得できない・評価できない場合は**その理由を残して次へ進む**。
"""

from __future__ import annotations

from typing import Any

from matkit.agent.models import Step
from matkit.agent.run import RunAborted, RunEngine, RunPaused

PLAN = (
    Step(id="s1", title="収集元と保存済み文書を確認"),
    Step(id="s2", title="原本から抽出（未抽出のものだけ）"),
    Step(id="s3", title="相関式の評価（要求温度がある場合）"),
    Step(id="s4", title="正規化（`unit`。変換前の値も残す）"),
    Step(id="s5", title="検査（スキーマ・次元・妥当性）"),
    Step(id="s6", title="要求との差を集計し、結果案を作成"),
)


def run(engine: RunEngine) -> None:
    """Run を進める。完了済みのステップは飛ばすので、一時停止・承認待ちから再開できる。

    失敗はステップ単位で記録し、Run を failed にする。中止は `aborted`。
    """
    if not engine.run.steps:
        # PLAN の Step を共有しない（Run ごとに独立した状態を持たせる）
        engine.set_plan([step.model_copy(deep=True) for step in PLAN])
    elif engine.run.status == "draft":
        engine.run.status = "running"
    try:
        documents = _step_sources_and_documents(engine)
        _step_extract(engine, documents)
        _step_evaluate(engine)
        _step_normalize(engine)
        _step_check(engine)
        _step_report(engine)
    except RunPaused:
        return
    except RunAborted:
        engine.finish("aborted", error={"code": "aborted", "message": "中止された"})
        return
    except _Abort as abort:
        engine.run.error = abort.error
        engine.finish("failed", error=abort.error)
        return

    if engine.run.pending is not None or engine.run.status == "awaiting_human":
        return
    if engine.run.goal.policy.report == "human" and engine.run.status == "running":
        engine.request_approval(
            "finish_report",
            "結果案を確認して Run を完了してよいか（採否は別。Coverage は未実装）",
        )
        return
    engine.finish("succeeded")


def _documents_after(engine: RunEngine) -> list[dict[str, Any]]:
    """s1 を飛ばしたときの文書一覧（スキップ済みでも後続が必要とする）。"""
    return [entry.summary() for entry in engine.workspace.documents() if entry.document]


def _previous(engine: RunEngine, step_id: str) -> None:
    """スキップしたステップは何もせず戻る。"""
    return None


def _skip_if_done(engine: RunEngine, step_id: str) -> bool:
    step = engine.run.step(step_id)
    return step.status in {"succeeded", "skipped"}


class _Abort(Exception):
    def __init__(self, error: dict[str, str]) -> None:
        super().__init__(error.get("message", ""))
        self.error = error


def _fail(engine: RunEngine, step_id: str, detail: str, error: dict[str, str]) -> None:
    engine.finish_step(step_id, "failed", detail)
    raise _Abort(error)


def _step_sources_and_documents(engine: RunEngine) -> list[dict[str, Any]]:
    step_id = "s1"
    if _skip_if_done(engine, step_id):
        return _documents_after(engine)
    engine.checkpoint(step_id)
    engine.begin_step(step_id)
    sources = engine.call_tool("sources.list", {}, step_id=step_id)
    if sources.status != "succeeded":
        _fail(engine, step_id, "収集元を取得できなかった", sources.error or {"code": "sources"})

    documents = engine.call_tool("documents.list", {}, step_id=step_id)
    if documents.status != "succeeded":
        _fail(
            engine,
            step_id,
            "文書一覧を取得できなかった",
            documents.error or {"code": "documents"},
        )

    available = (sources.output or {}).get("sources", [])
    adopted = [source["id"] for source in available if source.get("fetch_enabled")]
    found = (documents.output or {}).get("documents", [])
    readable = [entry for entry in found if not entry.get("error")]
    unreadable = [entry for entry in found if entry.get("error")]
    for entry in unreadable:
        engine.note(f"unreadable document: {entry.get('path')} ({entry.get('error')})")
    if found and not readable:
        _fail(
            engine,
            step_id,
            "保存済み文書を 1 件も読めない",
            {
                "code": "unreadable_documents",
                "message": "保存済みの材料文書がすべて読めない",
                "hint": "文書の JSON を確認するか、`matkit extract --out` で作り直す",
            },
        )
    detail = f"収集元 {len(adopted)} 件（取得可）/ 保存済み文書 {len(readable)} 件"
    if unreadable:
        detail += f"（読めない {len(unreadable)} 件）"
    engine.finish_step(step_id, "succeeded", detail)
    return readable


def _step_extract(engine: RunEngine, documents: list[dict[str, Any]]) -> None:
    step_id = "s2"
    if _skip_if_done(engine, step_id):
        return
    engine.checkpoint(step_id)
    engine.begin_step(step_id)
    if documents:
        engine.finish_step(
            step_id, "skipped", f"既存の文書 {len(documents)} 件を使う（抽出しない）"
        )
        return

    raws = [record for record in engine.settings.store.list_raws()]
    if not raws:
        _fail(
            engine,
            step_id,
            "抽出できる原本も文書も無い",
            {
                "code": "no_input",
                "message": "原本も材料文書も無い",
                "hint": "`matkit fetch` で取得するか、`matkit extract --out` で文書を作る",
            },
        )
    extracted = 0
    for raw in raws:
        action = engine.call_tool("extract", {"raw_id": raw.raw_id}, step_id=step_id)
        if action.status == "succeeded":
            extracted += 1
        else:
            engine.note(f"not extracted: {raw.raw_id} ({action.error})")
    if extracted == 0:
        _fail(
            engine,
            step_id,
            "1 件も抽出できなかった",
            {"code": "extract_failed", "message": "どの原本からも物性値を抽出できなかった"},
        )
    engine.finish_step(step_id, "succeeded", f"{extracted} 件の原本から抽出した")


def _step_evaluate(engine: RunEngine) -> None:
    """要求温度があるときだけ、未評価の相関式を評価する（決定論）。"""
    step_id = "s3"
    if _skip_if_done(engine, step_id):
        return _previous(engine, step_id)
    engine.checkpoint(step_id)
    engine.begin_step(step_id)
    temperatures = _requirement_temperatures(engine)
    if not temperatures:
        engine.finish_step(step_id, "skipped", "要求に温度の指定が無い")
        return
    targets = [
        entry
        for entry in engine.workspace.documents()
        if entry.document is not None
        and entry.document.correlations
        and _needs_evaluation(entry.document, temperatures)
    ]
    if not targets:
        engine.finish_step(step_id, "skipped", "評価が必要な相関式は無い")
        return
    added = 0
    for entry in targets:
        action = engine.call_tool(
            "evaluate",
            {"doc_id": entry.id, "temperatures": temperatures},
            step_id=step_id,
        )
        if action.status == "succeeded":
            added += int((action.output or {}).get("added") or 0)
        else:
            engine.note(f"not evaluated: {entry.path} ({action.error})")
    engine.finish_step(
        step_id,
        "succeeded",
        f"{len(targets)} 件の相関式を {', '.join(temperatures)} で評価（{added} 値）",
    )


def _requirement_temperatures(engine: RunEngine) -> list[str]:
    """プロファイルの要求温度を、`unit` が解釈できる文字列で集める（最大 4 件）。"""
    profile = engine.workspace.profile(engine.run.goal.profile_id)
    found: list[str] = []
    for item in profile.get("requirements", []):
        temperature = item.get("temperature") or {}
        kind = temperature.get("kind")
        unit = temperature.get("unit") or ""
        if kind == "point" and temperature.get("value"):
            value = f"{temperature['value']} {unit}".strip()
            if value not in found:
                found.append(value)
        elif kind == "range":
            for key in ("low", "high"):
                if temperature.get(key):
                    value = f"{temperature[key]} {unit}".strip()
                    if value not in found:
                        found.append(value)
        if len(found) >= 4:
            break
    return found


def _needs_evaluation(document: Any, temperatures: list[str]) -> bool:
    """既に同じ相関式を同じ温度で評価していれば False（重複を避ける）。"""
    wanted = {temperature.strip().lower() for temperature in temperatures}
    for record in document.properties:
        if not record.derivation:
            continue
        if str(record.derivation.temperature_k) in {value.rstrip("k").strip() for value in wanted}:
            return False
    return True


def _step_normalize(engine: RunEngine) -> None:
    step_id = "s4"
    if _skip_if_done(engine, step_id):
        return _previous(engine, step_id)
    engine.checkpoint(step_id)
    engine.begin_step(step_id)
    targets = _documents(engine, require="normalize")
    if not targets:
        engine.finish_step(step_id, "skipped", "正規化が必要な文書は無い")
        return
    done = failed = 0
    for entry in targets:
        action = engine.call_tool("normalize", {"doc_id": entry["id"]}, step_id=step_id)
        if action.status == "succeeded":
            done += 1
        else:
            failed += 1
            engine.note(f"not normalized: {entry['path']} ({action.error})")
    if done == 0:
        _fail(
            engine,
            step_id,
            "正規化できなかった",
            _last_tool_error(engine, "normalize")
            or {
                "code": "normalize_failed",
                "message": "`unit` が無い、または文書がストア外にある",
            },
        )
    detail = f"{done} 件を正規化" + (f"、{failed} 件は失敗" if failed else "")
    engine.finish_step(step_id, "succeeded", detail)


def _step_check(engine: RunEngine) -> None:
    step_id = "s5"
    if _skip_if_done(engine, step_id):
        return _previous(engine, step_id)
    engine.checkpoint(step_id)
    engine.begin_step(step_id)
    targets = _documents(engine, require="check")
    if not targets:
        engine.finish_step(step_id, "skipped", "検査対象の文書は無い")
        return
    done = 0
    summary: list[str] = []
    for entry in targets:
        action = engine.call_tool("check", {"doc_id": entry["id"]}, step_id=step_id)
        if action.status != "succeeded":
            engine.note(f"not checked: {entry['path']} ({action.error})")
            continue
        done += 1
        output = action.output or {}
        summary.append(f"{output.get('errors')}E/{output.get('warnings')}W")
    if done == 0:
        _fail(
            engine,
            step_id,
            "検査できなかった",
            _last_tool_error(engine, "check")
            or {
                "code": "check_failed",
                "message": "検査を実行できなかった（`unit` を確認する）",
            },
        )
    engine.finish_step(step_id, "succeeded", f"{done} 件を検査: {', '.join(summary)}")


def _step_report(engine: RunEngine) -> None:
    step_id = "s6"
    if _skip_if_done(engine, step_id):
        return _previous(engine, step_id)
    engine.checkpoint(step_id)
    engine.begin_step(step_id)
    summary = engine.call_tool(
        "library.summary",
        {
            "requirements": engine.run.goal.requirements,
            "allowed_value_basis": engine.run.goal.allowed_value_basis,
        },
        step_id=step_id,
    )
    if summary.status != "succeeded":
        _fail(
            engine,
            step_id,
            "要求の集計に失敗した",
            summary.error or {"code": "summary_failed"},
        )

    documents = [entry for entry in _documents(engine, require=None)]
    payload: dict[str, Any] = {
        "schema_version": "0.1.0-draft",
        "run_id": engine.run.run_id,
        "profile_id": engine.run.goal.profile_id,
        "profile_revision": engine.run.goal.profile_revision,
        "agent": engine.run.agent.name,
        "goal": {
            "material_key": engine.run.goal.material_key,
            "requirements": engine.run.goal.requirements,
            "allowed_value_basis": engine.run.goal.allowed_value_basis,
        },
        "summary": summary.output or {},
        "documents": [
            {
                "path": entry["path"],
                "properties": entry["properties"],
                "correlations": entry["correlations"],
                "errors": (entry.get("report") or {}).get("errors"),
                "warnings": (entry.get("report") or {}).get("warnings"),
            }
            for entry in documents
        ],
        "notes": list(engine.run.notes),
        "limits": [
            "Coverage（未取得／候補／検証済み／採用済み）は未実装。件数のみで適合判定は行わない",
            "値種別は導出値（相関式の評価）とそれ以外で区別している。条件の一致は確認していない",
            "この Run はネットワーク取得を"
            + ("許可している" if engine.run.goal.policy.network != "deny" else "行っていない"),
        ],
    }
    report = engine.call_tool("report.write", {"payload": payload}, step_id=step_id)
    if report.status != "succeeded":
        _fail(engine, step_id, "結果案を書けなかった", report.error or {"code": "report_failed"})

    rows = (summary.output or {}).get("requirements", [])
    total_values = sum(int(row.get("values") or 0) for row in rows)
    empty = [
        row["property"]
        for row in (summary.output or {}).get("requirements", [])
        if not row.get("values")
    ]
    detail = f"要求 {len(engine.run.goal.requirements)} 件 / 値 {total_values} 件"
    if empty:
        detail += f"（値が無い物性: {', '.join(empty)}）"
    engine.finish_step(step_id, "succeeded", detail)


def _last_tool_error(engine: RunEngine, tool: str) -> dict[str, str] | None:
    for action in reversed(engine.run.actions):
        if action.tool == tool and action.status == "failed" and action.error:
            return dict(action.error)
    return None


def _documents(engine: RunEngine, *, require: str | None) -> list[dict[str, Any]]:
    """Run の対象文書を、必要な処理（normalize/check）に応じて絞る。"""
    entries = []
    for entry in engine.workspace.documents():
        if entry.document is None:
            continue
        summary = entry.summary()
        if require == "normalize":
            needs = any(
                record.property and record.normalized is None and record.normalization_error is None
                for record in entry.document.properties
            )
            if not needs:
                continue
        if require == "check" and entry.document.report is not None:
            continue
        entries.append(summary)
    return entries


__all__ = ["PLAN", "run"]
