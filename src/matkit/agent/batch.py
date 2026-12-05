"""差分駆動バッチ（`docs/14-batch-plan.md` の B-0 / B-1）。

Target（調査プロファイル）とストアの差分を出し（plan）、ローカルで埋められる操作だけを
実行する（run）。**充足を偽らない**: 条件の一致は Coverage（A2）まで判定しないので、
「値があり、許容種別に合い、正規化・検査済み」までを `no_needs` と呼び、適合とは書かない。

ネットワークは plan では使わない。run でも既定は `deny`。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from matkit.agent.models import RunPolicy, Step
from matkit.agent.run import RunEngine
from matkit.config import Settings, catalog_materials, material_links
from matkit.models import MaterialDocument, Open, Strict, utc_now
from matkit.store import dump_json, load_json
from matkit.workspace import Workspace

BATCH_SCHEMA_VERSION = "0.1.0-draft"

NeedKind = Literal[
    "missing_value",
    "basis_mismatch",
    "unevaluated",
    "unnormalized",
    "unchecked",
    "no_source",
    "condition_unknown",
]
ActionTool = Literal["evaluate", "extract", "normalize", "check", "fetch", "handoff"]
TargetStatus = Literal["no_needs", "needs_actions", "handoff"]


class Need(Strict):
    """Target とストアの差分 1 件。"""

    kind: NeedKind
    property: str | None = None
    detail: str


class PlannedAction(Strict):
    """Need を埋める操作。`handoff` は人が行う（自動化しない）。"""

    tool: ActionTool
    targets: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    reason: str
    network: bool = False


class TargetPlan(Strict):
    profile_id: str
    revision: int = 1
    material_key: str | None = None
    needs: list[Need] = Field(default_factory=list)
    actions: list[PlannedAction] = Field(default_factory=list)
    status: TargetStatus = "no_needs"
    note: str | None = None


class BatchPlan(Strict):
    schema_version: str = BATCH_SCHEMA_VERSION
    batch_id: str
    created_at: datetime = Field(default_factory=utc_now)
    network: str = "deny"
    budget_fetches: int = 0
    profiles: list[str] = Field(default_factory=list)
    targets: list[TargetPlan] = Field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        counts = {"no_needs": 0, "needs_actions": 0, "handoff": 0}
        needs: dict[str, int] = {}
        for target in self.targets:
            counts[target.status] = counts.get(target.status, 0) + 1
            for need in target.needs:
                needs[need.kind] = needs.get(need.kind, 0) + 1
        return {"targets": len(self.targets), **counts, "needs": needs}


class BatchResult(Strict):
    schema_version: str = BATCH_SCHEMA_VERSION
    batch_id: str
    created_at: datetime = Field(default_factory=utc_now)
    plan: BatchPlan
    runs: list[dict[str, Any]] = Field(default_factory=list)
    status: str = "succeeded"

    def summary(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "status": self.status,
            "targets": len(self.plan.targets),
            "runs": [
                {
                    "profile_id": run.get("profile_id"),
                    "run_id": run.get("run_id"),
                    "status": run.get("status"),
                    "actions": run.get("actions"),
                }
                for run in self.runs
            ],
        }


# --- 差分（plan） ---


def _basis_of(record: Any) -> str:
    return "calculated" if record.derivation else "measured"


def _documents_for(workspace: Workspace, material_key: str | None) -> tuple[list[Any], int]:
    """対象材料の文書と、材料が一致しなかった文書の件数を返す。"""
    entries = [entry for entry in workspace.documents() if entry.document is not None]
    if not material_key:
        return entries, 0
    matched = [entry for entry in entries if (entry.document.material.key or "") == material_key]
    return matched, len(entries) - len(matched)


def _catalog_links(material_key: str | None) -> list[dict[str, Any]]:
    for material in catalog_materials():
        if str(material.get("key")) == str(material_key):
            return material_links(material)
    return []


def plan_target(
    workspace: Workspace, profile: dict[str, Any], *, network: str = "deny"
) -> TargetPlan:
    profile_id = str(profile["profile_id"])
    material = profile.get("material") or {}
    material_key = material.get("key")
    requirements = [item for item in profile.get("requirements", []) if item.get("property")]
    target = TargetPlan(
        profile_id=profile_id,
        revision=int(profile.get("revision", 1)),
        material_key=material_key,
    )

    documents, unmatched = _documents_for(workspace, material_key)
    if unmatched:
        target.note = f"材料が一致しない文書 {unmatched} 件は対象外（材料キーを確認）"

    raw_ids = [record.raw_id for record in workspace.settings.store.list_raws()]
    links = _catalog_links(material_key)

    evaluate_targets: dict[str, list[str]] = {}
    normalize_ids: set[str] = set()
    check_ids: set[str] = set()

    for requirement in requirements:
        prop = str(requirement["property"])
        allowed = [str(item) for item in requirement.get("allowed_value_basis") or []]
        temperatures = _temperatures(requirement)
        records: list[tuple[Any, Any]] = [
            (entry, record)
            for entry in documents
            for record in entry.document.properties
            if record.property == prop
        ]

        if not records:
            _needs_for_missing(target, documents, raw_ids, links, prop, network, evaluate_targets)
        else:
            basis = sorted({_basis_of(record) for _, record in records})
            if allowed and not set(basis) & set(allowed):
                target.needs.append(
                    Need(
                        kind="basis_mismatch",
                        property=prop,
                        detail=(
                            f"要求 {', '.join(allowed)} に対してあるのは {', '.join(basis)} のみ"
                        ),
                    )
                )
                target.actions.append(
                    PlannedAction(
                        tool="handoff",
                        reason=(
                            f"{prop} の {'/'.join(allowed)} の資料を探す（取得では解決しない）"
                        ),
                        params={"property": prop},
                    )
                )

        # 未評価の相関式（要求温度があるとき）
        if temperatures:
            with_correlation = [
                entry
                for entry in documents
                if any(
                    correlation.property in {prop, None}
                    for correlation in entry.document.correlations
                )
            ]
            missing_temps = [
                temperature
                for temperature in temperatures
                if not _has_derived_at(documents, prop, temperature)
            ]
            evaluable = any(
                correlation.form is not None
                for entry in with_correlation
                for correlation in entry.document.correlations
                if correlation.property in {prop, None}
            )
            if with_correlation and missing_temps and not evaluable:
                target.needs.append(
                    Need(
                        kind="unevaluated",
                        property=prop,
                        detail="相関式はあるが、matkit が評価できる形ではない（保存のみ）",
                    )
                )
                target.actions.append(
                    PlannedAction(
                        tool="handoff",
                        reason=f"{prop} の式を確認する（区分多項式などは未対応）",
                        params={"property": prop},
                    )
                )
            elif with_correlation and missing_temps:
                target.needs.append(
                    Need(
                        kind="unevaluated",
                        property=prop,
                        detail=f"{', '.join(missing_temps)} の評価値が無い（係数は保存済み）",
                    )
                )
                evaluate_targets[prop] = missing_temps

        for entry, record in records:
            if record.normalized is None and record.normalization_error is None:
                normalize_ids.add(entry.id)
            if entry.document.report is None:
                check_ids.add(entry.id)

    for prop, temperatures in evaluate_targets.items():
        target.actions.append(
            PlannedAction(
                tool="evaluate",
                targets=[entry.id for entry in documents if entry.document.correlations],
                params={"temperatures": temperatures},
                reason=f"{prop} を {', '.join(temperatures)} で評価する（保存済み係数）",
            )
        )
    if normalize_ids:
        target.actions.append(
            PlannedAction(
                tool="normalize",
                targets=sorted(normalize_ids),
                reason="正規化していない値がある（`unit`。ネットワーク不要）",
            )
        )
    if check_ids:
        target.actions.append(
            PlannedAction(
                tool="check",
                targets=sorted(check_ids),
                reason="検査していない文書がある",
            )
        )

    target.status = _status_of(target)
    return target


def _needs_for_missing(
    target: TargetPlan,
    documents: list[Any],
    raw_ids: list[str],
    links: list[dict[str, Any]],
    prop: str,
    network: str,
    evaluate_targets: dict[str, list[str]],
) -> None:
    if documents:
        target.needs.append(
            Need(
                kind="missing_value",
                property=prop,
                detail="資料はあるが、この物性の値が無い（抽出し直しても増えない見込み）",
            )
        )
        target.actions.append(
            PlannedAction(
                tool="handoff",
                reason=f"{prop} を載せた資料を探す（既存資料には無い）",
                params={"property": prop},
            )
        )
        return
    if raw_ids:
        target.needs.append(
            Need(kind="missing_value", property=prop, detail="原本はあるが文書がまだ無い")
        )
        target.actions.append(
            PlannedAction(
                tool="extract",
                targets=raw_ids,
                reason="保存済み原本から抽出する（ネットワーク不要）",
            )
        )
        return
    if links and network != "deny":
        target.needs.append(
            Need(kind="missing_value", property=prop, detail="原本も文書も無い（リンクはある）")
        )
        target.actions.append(
            PlannedAction(
                tool="fetch",
                targets=[str(link["source"]) for link in links],
                params={"material": target.material_key},
                reason="宣言済みの収集元から取得する（予算・間隔の範囲）",
                network=True,
            )
        )
        return
    target.needs.append(
        Need(
            kind="no_source",
            property=prop,
            detail="原本も文書もリンクも無い（取得先を人が決める）",
        )
    )
    target.actions.append(
        PlannedAction(
            tool="handoff",
            reason=f"{prop} の出典を探し、宣言に追加する（Batch は採用しない）",
            params={"property": prop},
        )
    )
    _ = evaluate_targets


def _temperatures(requirement: dict[str, Any]) -> list[str]:
    temperature = requirement.get("temperature") or {}
    unit = str(temperature.get("unit") or "")
    kind = temperature.get("kind")
    values: list[str] = []
    if kind == "point" and temperature.get("value"):
        values.append(f"{temperature['value']} {unit}".strip())
    elif kind == "range":
        for key in ("low", "high"):
            if temperature.get(key):
                values.append(f"{temperature[key]} {unit}".strip())
    return values[:2]


def _has_derived_at(documents: list[Any], prop: str, temperature: str) -> bool:
    """指定温度の導出値があるか（`unit` で換算せず、文字列の数値で比較する）。"""
    number = _leading_number(temperature)
    for entry in documents:
        for record in entry.document.properties:
            if record.property != prop or record.derivation is None:
                continue
            if _leading_number(record.derivation.temperature_k) == number:
                return True
    return False


def _leading_number(text: str) -> str:
    match = ""
    for char in str(text).strip():
        if char.isdigit() or char == ".":
            match += char
        elif match:
            break
    return match or str(text).strip()


def _status_of(target: TargetPlan) -> TargetStatus:
    if any(action.tool == "handoff" for action in target.actions):
        return "handoff"
    if target.actions:
        return "needs_actions"
    return "no_needs"


def build_plan(
    settings: Settings,
    *,
    profile_ids: list[str] | None = None,
    properties: list[str] | None = None,
    network: str = "deny",
    budget_fetches: int = 0,
    batch_id: str | None = None,
) -> BatchPlan:
    """差分だけを出す（書き込み・取得をしない）。"""
    workspace = Workspace(settings=settings, documents_paths=[])
    available = {item["profile_id"] for item in workspace.profiles() if not item.get("invalid")}
    targets = []
    for profile_id in profile_ids or sorted(available):
        if profile_id not in available:
            raise ValueError(f"profile not found: {profile_id}")
        profile = workspace.profile(profile_id)
        if properties:
            profile = {
                **profile,
                "requirements": [
                    item
                    for item in profile.get("requirements", [])
                    if str(item.get("property")) in set(properties)
                ],
            }
        targets.append(plan_target(workspace, profile, network=network))
    return BatchPlan(
        batch_id=batch_id or _new_batch_id(),
        network=network,
        budget_fetches=budget_fetches,
        profiles=[target.profile_id for target in targets],
        targets=targets,
    )


def _new_batch_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


# --- 実行（run） ---


def execute_plan(
    settings: Settings,
    plan: BatchPlan,
    *,
    report_approval: str = "auto",
    stop_on_error: bool = False,
    max_rounds: int = 3,
) -> BatchResult:
    """plan のうち、ローカルで実行できる操作を Run として実行する。

    1 回の plan では見えない差分（抽出したら評価が必要、など）があるため、
    実行後に差分を計算し直し、ローカルの操作が残っていれば同じ Run で続ける。
    `handoff`（人の作業）だけが残ったら終了する。
    """
    workspace = Workspace(settings=settings, documents_paths=[])
    result = BatchResult(batch_id=plan.batch_id, plan=plan)
    for initial in plan.targets:
        local = [action for action in initial.actions if action.tool != "handoff"]
        if not local or initial.status == "no_needs":
            result.runs.append(
                {
                    "profile_id": initial.profile_id,
                    "run_id": None,
                    "status": "skipped",
                    "actions": 0,
                    "reason": "差分なし（または人の作業のみ）",
                }
            )
            continue

        engine = RunEngine.create(
            settings,
            profile_id=initial.profile_id,
            network=plan.network,
            budget_fetches=plan.budget_fetches,
            report_approval=report_approval,
            run_id=f"{plan.batch_id}-{initial.profile_id}"[:80],
        )
        target = initial
        executed = 0
        failed = False
        for round_index in range(1, max_rounds + 1):
            actions = [action for action in target.actions if action.tool != "handoff"]
            if not actions:
                break
            for index, action in enumerate(actions, start=1):
                step_id = f"r{round_index}-{index}"
                step = Step(id=step_id, title=_action_title(action))
                engine.run.steps.append(step)
                engine.set_plan(engine.run.steps)
                engine.checkpoint(step_id)
                engine.begin_step(step_id)
                if action.tool == "fetch" and plan.network == "deny":
                    engine.finish_step(step_id, "skipped", "ネットワーク方針が deny")
                    continue
                outcome = _run_action(engine, action)
                executed += 1
                status = "failed" if outcome.failed else "succeeded"
                engine.finish_step(step_id, status, outcome.detail)
                failed = failed or outcome.failed
            if failed and stop_on_error:
                engine.finish(
                    "failed",
                    error={"code": "batch_stopped", "message": "失敗で中断した"},
                )
                result.runs.append(_run_summary(engine, target, failed=True))
                result.status = "failed"
                return result
            # 差分を計算し直して、ローカルで埋められるものが残っていれば続ける
            profile = workspace.profile(target.profile_id)
            follow_up = plan_target(workspace, profile, network=plan.network)
            if not [action for action in follow_up.actions if action.tool != "handoff"]:
                target = follow_up
                break
            target = follow_up

        step = Step(id="summary", title="要求との差を集計し、結果案を作成")
        engine.run.steps.append(step)
        engine.set_plan(engine.run.steps)
        engine.begin_step("summary")
        summary = _write_report(engine, workspace, target, plan, initial_needs=initial.needs)
        engine.finish_step("summary", "succeeded", summary)
        if report_approval == "human":
            engine.request_approval(
                "finish_report",
                "結果案を確認して Run を完了してよいか（採否は別）",
            )
        else:
            engine.finish("succeeded")
        entry = _run_summary(engine, target, failed=failed)
        entry["actions"] = executed
        result.runs.append(entry)
        if failed:
            result.status = "failed"
    return result


class _Outcome(Strict):
    failed: bool = False
    detail: str = ""


def _run_action(engine: RunEngine, action: PlannedAction) -> _Outcome:
    if action.tool == "evaluate":
        return _run_per_document(
            engine,
            action,
            "evaluate",
            {"temperatures": action.params.get("temperatures") or []},
            count_key="added",
            label="値",
        )
    if action.tool == "normalize":
        return _run_per_document(
            engine, action, "normalize", {}, count_key="normalized", label="件"
        )
    if action.tool == "check":
        return _run_per_document(engine, action, "check", {}, count_key=None, label="件")
    if action.tool == "extract":
        return _run_per_target(
            engine, action, "extract", lambda raw_id: {"raw_id": raw_id}, label="原本"
        )
    if action.tool == "fetch":
        return _run_per_target(
            engine,
            action,
            "fetch",
            lambda source_id: {
                "source_id": source_id,
                "material": action.params.get("material"),
            },
            label="収集元",
        )
    raise ValueError(f"unsupported action: {action.tool}")


def _run_per_document(
    engine: RunEngine,
    action: PlannedAction,
    tool: str,
    extra: dict[str, Any],
    *,
    count_key: str | None,
    label: str,
) -> _Outcome:
    total = 0
    failures = 0
    for doc_id in action.targets:
        record = engine.call_tool(tool, {"doc_id": doc_id, **extra})
        if record.status != "succeeded":
            failures += 1
            continue
        if count_key:
            total += int((record.output or {}).get(count_key) or 0)
    detail = f"{len(action.targets) - failures} 件を処理"
    if count_key:
        detail += f"（{label} {total}）"
    if failures:
        detail += f"、{failures} 件失敗"
    return _Outcome(failed=failures == len(action.targets), detail=detail)


def _run_per_target(
    engine: RunEngine,
    action: PlannedAction,
    tool: str,
    arguments,
    *,
    label: str,
) -> _Outcome:
    failures = 0
    for name in action.targets:
        record = engine.call_tool(tool, arguments(name))
        if record.status != "succeeded":
            failures += 1
    detail = f"{label} {len(action.targets) - failures} 件を処理"
    if failures:
        detail += f"、{failures} 件失敗"
    return _Outcome(failed=failures == len(action.targets), detail=detail)


def _action_title(action: PlannedAction) -> str:
    titles = {
        "evaluate": "相関式の評価",
        "extract": "原本から抽出",
        "normalize": "正規化",
        "check": "検査",
        "fetch": "取得（宣言済みのみ）",
    }
    return titles.get(action.tool, action.tool)


def _write_report(
    engine: RunEngine,
    workspace: Workspace,
    target: TargetPlan,
    plan: BatchPlan,
    *,
    initial_needs: list[Need] | None = None,
) -> str:
    profile = workspace.profile(target.profile_id)
    requirements = [str(item.get("property")) for item in profile.get("requirements", [])]
    allowed: list[str] = []
    for item in profile.get("requirements", []):
        for value in item.get("allowed_value_basis") or []:
            if value not in allowed:
                allowed.append(str(value))
    summary = engine.call_tool(
        "library.summary",
        {"requirements": requirements, "allowed_value_basis": allowed},
    )
    documents = _documents_for(workspace, target.material_key)[0]
    payload = {
        "schema_version": "0.1.0-draft",
        "run_id": engine.run.run_id,
        "batch_id": plan.batch_id,
        "profile_id": target.profile_id,
        "profile_revision": target.revision,
        "agent": engine.run.agent.name,
        "goal": {
            "material_key": target.material_key,
            "requirements": requirements,
            "allowed_value_basis": allowed,
        },
        "summary": summary.output or {},
        "documents": [
            {
                "path": str(entry.path),
                "properties": len(entry.document.properties),
                "correlations": len(entry.document.correlations),
                "errors": (entry.document.report.errors if entry.document.report else None),
                "warnings": (entry.document.report.warnings if entry.document.report else None),
            }
            for entry in documents
        ],
        "needs": [need.model_dump(mode="json") for need in (initial_needs or target.needs)],
        "remaining_needs": [need.model_dump(mode="json") for need in target.needs],
        "limits": [
            "Coverage（未取得／候補／検証済み／採用済み）は未実装。件数のみで適合判定は行わない",
            "条件（温度・グレード）の一致は確認していない",
            "この Run はネットワーク取得を"
            + ("許可している" if plan.network != "deny" else "行っていない"),
        ],
    }
    record = engine.call_tool("report.write", {"payload": payload})
    if record.status != "succeeded":
        return "結果案を書けなかった"
    rows = (summary.output or {}).get("requirements", [])
    values = sum(int(row.get("values") or 0) for row in rows)
    return f"要求 {len(requirements)} 件 / 値 {values} 件"


def _run_summary(engine: RunEngine, target: TargetPlan, *, failed: bool) -> dict[str, Any]:
    actions = [record for record in engine.run.actions]
    return {
        "profile_id": target.profile_id,
        "run_id": engine.run.run_id,
        "status": "failed" if failed else engine.run.status,
        "actions": len(actions),
        "report": engine.run.artifacts.get("json"),
        "needs": [need.kind for need in target.needs],
    }


# --- ダイジェスト ---

NEED_TEXT = {
    "missing_value": "値が無い",
    "basis_mismatch": "必要な値種別が無い",
    "unevaluated": "未評価の相関式",
    "unnormalized": "未正規化",
    "unchecked": "未検査",
    "no_source": "出典が無い",
    "condition_unknown": "条件不明",
}

ACTION_TEXT = {
    "evaluate": "評価",
    "extract": "抽出",
    "normalize": "正規化",
    "check": "検査",
    "fetch": "取得",
    "handoff": "人へ",
}


def digest_markdown(plan: BatchPlan, result: BatchResult | None = None) -> str:
    lines = [f"# バッチ {plan.batch_id}", ""]
    lines.append(f"- 対象: {', '.join(plan.profiles) or '—'}")
    lines.append(f"- ネットワーク: {plan.network} / 取得上限: {plan.budget_fetches}")
    summary = plan.summary()
    lines.append(
        f"- 差分: {summary['needs'] or 'なし'} / 状態: "
        f"差分なし {summary['no_needs']}・"
        f"要実行 {summary['needs_actions']}・人へ {summary['handoff']}"
    )
    lines.append("")
    for target in plan.targets:
        lines.append(f"## {target.profile_id}（{target.material_key or '材料未指定'}）")
        lines.append("")
        if target.needs:
            lines.append("| 差分 | 物性 | 内容 |")
            lines.append("| --- | --- | --- |")
            for need in target.needs:
                label = NEED_TEXT.get(need.kind, need.kind)
                lines.append(f"| {label} | {need.property or '—'} | {need.detail} |")
        else:
            lines.append(
                "差分なし（値があり、許容種別に合い、正規化・検査済み）。"
                "**条件の一致は未確認**（Coverage 未実装）。"
            )
        if target.actions:
            lines.append("")
            lines.append("| 操作 | 対象 | 理由 |")
            lines.append("| --- | --- | --- |")
            for action in target.actions:
                target_text = ", ".join(str(item) for item in action.targets) or "—"
                tool = ACTION_TEXT.get(action.tool, action.tool)
                lines.append(f"| {tool} | {target_text} | {action.reason} |")
        if target.note:
            lines.append("")
            lines.append(f"注意: {target.note}")
        lines.append("")
    if result is not None:
        lines.append("## 実行結果")
        lines.append("")
        lines.append("| profile | run | 状態 | 操作数 | 結果案 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for run in result.runs:
            lines.append(
                f"| {run.get('profile_id')} | {run.get('run_id') or '—'} | "
                f"{run.get('status')} | {run.get('actions')} | {run.get('report') or '—'} |"
            )
        lines.append("")
        if result.status != "succeeded":
            lines.append(
                f"**失敗あり**: 状態 {result.status}。`matkit run status <run_id>` で確認する。"
            )
            lines.append("")
    lines.append("朝の確認: `matkit qt` の承認インボックス、または `matkit batch status` を見る。")
    lines.append("")
    return "\n".join(lines)


# --- 保存 ---


def save_batch(settings: Settings, plan: BatchPlan, result: BatchResult | None) -> Path:
    directory = settings.store.batch_dir(plan.batch_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "plan.json").write_text(dump_json(plan.model_dump(mode="json")), encoding="utf-8")
    digest = digest_markdown(plan, result)
    (directory / "digest.md").write_text(digest, encoding="utf-8")
    payload = {
        "schema_version": BATCH_SCHEMA_VERSION,
        "batch_id": plan.batch_id,
        "plan": plan.model_dump(mode="json"),
        "result": result.model_dump(mode="json") if result else None,
        "summary": (result or BatchResult(batch_id=plan.batch_id, plan=plan)).summary(),
    }
    path = directory / "batch.json"
    path.write_text(dump_json(payload), encoding="utf-8")
    return path


def load_batch(settings: Settings, batch_id: str) -> dict[str, Any]:
    path = settings.store.batch_dir(batch_id) / "batch.json"
    if not path.exists():
        raise FileNotFoundError(batch_id)
    return load_json(path)


def list_batches(settings: Settings) -> list[dict[str, Any]]:
    batches = []
    for path in sorted(settings.store.batches_dir.glob("*/batch.json"), reverse=True):
        try:
            batches.append(load_json(path))
        except (OSError, ValueError):
            continue
    return batches


__all__ = [
    "BATCH_SCHEMA_VERSION",
    "BatchPlan",
    "BatchResult",
    "Need",
    "PlannedAction",
    "TargetPlan",
    "build_plan",
    "digest_markdown",
    "execute_plan",
    "list_batches",
    "load_batch",
    "plan_target",
    "save_batch",
]


def _unused() -> None:  # pragma: no cover
    _ = (MaterialDocument, Open, RunPolicy)
