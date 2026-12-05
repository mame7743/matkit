"""Run エンジン: ポリシー判定・ツール実行・イベント記録。

`matkit run start/status` と（将来の）GUI は、このエンジンだけを通して Run を進める。
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from matkit.agent.models import (
    ActionRecord,
    AgentInfo,
    DecisionRecord,
    Goal,
    PendingApproval,
    Run,
    RunPolicy,
    Step,
    StepStatus,
)
from matkit.agent.tools import TOOLS, ToolContext, ToolError, policy_denial
from matkit.config import Settings
from matkit.errors import DataError, MatkitError
from matkit.models import utc_now
from matkit.store import dump_json, load_json
from matkit.workspace import Workspace, WorkspaceError


class RunPaused(Exception):
    """一時停止でスクリプトを抜ける（状態は run.json に残っている）。"""


class RunAborted(Exception):
    """中止でスクリプトを抜ける。"""


class RunError(MatkitError):
    code = "run_error"
    exit_code = 3


_SAFE = re.compile(r"[^a-z0-9]+")


def _slug(text: str) -> str:
    return _SAFE.sub("-", text.strip().lower()).strip("-")[:40] or "run"


class RunEngine:
    """1 つの Run を読み書きする。同時実行はしない（A0 は CLI のみ）。"""

    def __init__(self, settings: Settings, run: Run, workspace: Workspace) -> None:
        self.settings = settings
        self.run = run
        self.workspace = workspace
        self.context = ToolContext(
            settings=settings,
            workspace=workspace,
            documents_dir=settings.store.documents_dir,
        )
        self._pause_requested = False
        self._abort_requested = False
        self._fetches_used = sum(
            1 for action in run.actions if action.tool == "fetch" and action.status == "succeeded"
        )

    # --- 生成・読み込み ---
    @classmethod
    def create(
        cls,
        settings: Settings,
        *,
        profile_id: str,
        network: str = "deny",
        budget_fetches: int = 0,
        run_id: str | None = None,
        agent: AgentInfo | None = None,
        report_approval: str = "auto",
    ) -> RunEngine:
        workspace = Workspace(settings=settings, documents_paths=[])
        profile = _load_profile(workspace, profile_id)
        requirements, basis = _requirements_of(profile)
        policy = RunPolicy.model_validate(
            {
                "network": network,
                "budget": {"fetches": budget_fetches},
                "report": report_approval,
            }
        )
        run_identifier = run_id or _new_run_id(profile_id)
        run = Run(
            run_id=run_identifier,
            goal=Goal(
                profile_id=profile["profile_id"],
                profile_revision=int(profile.get("revision", 1)),
                material_key=(profile.get("material") or {}).get("key"),
                requirements=requirements,
                allowed_value_basis=basis,
                policy=policy,
            ),
            agent=agent or AgentInfo(),
        )
        engine = cls(settings, run, workspace)
        engine._prepare_dir()
        engine._write()
        engine._event(
            "run.created",
            {"run_id": run.run_id, "goal": run.goal.model_dump(mode="json")},
        )
        return engine

    @classmethod
    def load(cls, settings: Settings, run_id: str) -> RunEngine:
        path = settings.store.run_path(run_id)
        if not path.exists():
            raise RunError(f"run not found: {run_id}", hint="`matkit run list` で確認する")
        run = Run.model_validate(load_json(path))
        workspace = Workspace(settings=settings, documents_paths=[])
        return cls(settings, run, workspace)

    # --- パス ---
    @property
    def run_dir(self) -> Path:
        return self.settings.store.run_dir(self.run.run_id)

    def _prepare_dir(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)

    # --- 保存 ---
    def _write(self) -> None:
        self.run.updated_at = utc_now()
        path = self.settings.store.run_path(self.run.run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_json(self.run.model_dump(mode="json")), encoding="utf-8")

    def _event(self, event_type: str, data: dict[str, Any] | None = None) -> None:
        path = self.settings.store.events_path(self.run.run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        seq = self._last_seq() + 1
        record = {
            "seq": seq,
            "at": utc_now().isoformat(),
            "type": event_type,
            "data": data or {},
        }
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    def _last_seq(self) -> int:
        path = self.settings.store.events_path(self.run.run_id)
        if not path.exists():
            return 0
        last = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                last = int(json.loads(line)["seq"])
        return last

    # --- 人の操作（一時停止・中止・承認） ---
    def request_pause(self) -> None:
        """次のステップ境界で止める。実行中でなければ何もしない。"""
        self._pause_requested = True

    def request_abort(self) -> None:
        self._abort_requested = True
        self._pause_requested = False

    def resume(self) -> None:
        """一時停止・承認待ちから再開できる状態にする（スクリプトの再実行は呼び出し側）。"""
        self._pause_requested = False
        self._abort_requested = False
        if self.run.status == "paused":
            self.run.status = "running"
            self._write()
            self._event("run.resumed", {})

    @property
    def abort_requested(self) -> bool:
        return self._abort_requested

    def checkpoint(self, step_id: str) -> None:
        """ステップ開始時に呼ぶ。中止・一時停止をここで反映する。"""
        if self._abort_requested:
            step = self.run.step(step_id)
            step.status = "skipped"
            step.detail = "中止された"
            self._write()
            self._event("run.aborted", {"step": step_id})
            raise RunAborted()
        if self._pause_requested:
            self.run.status = "paused"
            self._write()
            self._event("run.paused", {"step": step_id})
            raise RunPaused()

    def request_approval(self, kind: str, summary: str) -> str:
        """人の判断待ちにする。`resolve_approval` で結論が出るまで Run は止まる。"""
        approval_id = f"p{len(self.run.decisions) + 1}"
        self.run.pending = PendingApproval(id=approval_id, kind=kind, summary=summary)
        self.run.status = "awaiting_human"
        self._write()
        self._event(
            "approval.requested",
            {"approval": approval_id, "kind": kind, "summary": summary},
        )
        return approval_id

    def resolve_approval(
        self,
        approve: bool,
        *,
        reason: str,
        reviewer: str = "local",
        scope: str | None = None,
    ) -> Run:
        """承認・却下を記録して Run を終える（A1 は結果案の確認のみ）。"""
        pending = self.run.pending
        if pending is None:
            raise RunError(
                "this run has no pending approval",
                hint="`matkit run status` で確認する",
            )
        if not reason.strip():
            raise RunError("a reason is required", hint="承認・却下の理由を書く")
        decision = DecisionRecord(
            id=f"d{len(self.run.decisions) + 1}",
            scope=scope or pending.kind,
            verdict="approved" if approve else "rejected",
            reason=reason.strip(),
        )
        self.run.decisions.append(decision)
        self.run.pending = None
        self._write()
        self._event(
            "decision.recorded",
            {
                "decision": decision.id,
                "approval": pending.id,
                "verdict": decision.verdict,
                "reason": decision.reason,
                "reviewer": reviewer,
            },
        )
        self.run.status = "succeeded" if approve else "aborted"
        self.run.updated_at = utc_now()
        self._write()
        self._event(
            "run.finished",
            {"status": self.run.status, "error": self.run.error},
        )
        return self.run

    # --- 計画 ---
    def set_plan(self, steps: list[Step]) -> None:
        self.run.steps = steps
        self.run.status = "running"
        self._write()
        self._event(
            "plan.proposed",
            {"steps": [{"id": s.id, "title": s.title} for s in steps]},
        )

    def begin_step(self, step_id: str) -> None:
        step = self.run.step(step_id)
        step.status = "running"
        self._write()
        self._event("step.started", {"step": step_id})

    def finish_step(self, step_id: str, status: StepStatus, detail: str | None = None) -> None:
        step = self.run.step(step_id)
        step.status = status
        if detail:
            step.detail = detail
        self._write()
        self._event("step.finished", {"step": step_id, "status": status, "detail": detail})

    def note(self, text: str) -> None:
        self.run.notes.append(text)
        self._write()

    # --- 実行 ---
    def call_tool(
        self, tool_name: str, arguments: dict[str, Any], *, step_id: str | None = None
    ) -> ActionRecord:
        """ツールを 1 回実行し、Action とイベントを残す。失敗しても例外にせず記録する。"""
        tool = TOOLS.get(tool_name)
        if tool is None:
            raise RunError(
                f"unknown tool: {tool_name}",
                hint=f"利用可能: {', '.join(sorted(TOOLS))}",
            )

        action = ActionRecord(
            id=self.run.next_action_id(),
            tool=tool_name,
            category=tool.category,
            arguments=arguments,
            started_at=utc_now(),
        )
        self.run.actions.append(action)
        if step_id:
            self.run.step(step_id).actions.append(action.id)
        self._write()
        self._event(
            "action.requested",
            {"action": action.id, "tool": tool_name, "step": step_id},
        )

        denial = policy_denial(
            tool,
            network=self.run.goal.policy.network,
            fetch_budget=self.run.goal.policy.budget.fetches,
            fetches_used=self._fetches_used,
        )
        if denial:
            action.status = "denied"
            action.error = denial
            action.finished_at = utc_now()
            action.duration_ms = 0
            self._write()
            self._event("action.denied", {"action": action.id, "tool": tool_name, **denial})
            return action

        started = time.monotonic()
        try:
            output = tool.handler(self.context, {**arguments, "_run_dir": str(self.run_dir)})
        except MatkitError as exc:
            action.status = "failed"
            action.error = {"code": exc.code, "message": exc.message}
            action.finished_at = utc_now()
            action.duration_ms = int((time.monotonic() - started) * 1000)
            self._write()
            self._event(
                "action.failed",
                {"action": action.id, "tool": tool_name, **action.error},
            )
            return action
        except Exception as exc:  # noqa: BLE001 - 記録して Run は続ける
            action.status = "failed"
            action.error = {
                "code": "internal",
                "message": f"{type(exc).__name__}: {exc}",
            }
            action.finished_at = utc_now()
            action.duration_ms = int((time.monotonic() - started) * 1000)
            self._write()
            self._event(
                "action.failed",
                {"action": action.id, "tool": tool_name, **action.error},
            )
            return action

        action.status = "succeeded"
        action.output = output
        action.finished_at = utc_now()
        action.duration_ms = int((time.monotonic() - started) * 1000)
        if tool_name == "fetch":
            self._fetches_used += 1
        if tool_name == "note.add" and output.get("text"):
            self.run.notes.append(str(output["text"]))
        if tool_name == "report.write":
            for key in ("json", "markdown"):
                if output.get(key):
                    self.run.artifacts[key] = str(output[key])
        self._write()
        self._event(
            "action.succeeded",
            {
                "action": action.id,
                "tool": tool_name,
                "duration_ms": action.duration_ms,
                "output_keys": sorted((output or {}).keys()),
            },
        )
        return action

    def finish(self, status: str, *, error: dict[str, str] | None = None) -> Run:
        self.run.status = status  # type: ignore[assignment]
        self.run.error = error
        self._write()
        self._event("run.finished", {"status": status, "error": error})
        return self.run

    # --- 参照 ---
    def events(self) -> list[dict[str, Any]]:
        path = self.settings.store.events_path(self.run.run_id)
        if not path.exists():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]


# --- ヘルパ ---


def _new_run_id(profile_id: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{_slug(profile_id)}"


def _load_profile(workspace: Workspace, profile_id: str) -> dict[str, Any]:
    try:
        return workspace.profile(profile_id)
    except (MatkitError, WorkspaceError) as exc:
        raise RunError(
            exc.message,
            hint="`matkit qt` の調査設定で作るか、studies/<id>/profile.json を用意する",
        ) from exc


def _requirements_of(profile: dict[str, Any]) -> tuple[list[str], list[str]]:
    requirements = [
        str(item.get("property"))
        for item in profile.get("requirements", [])
        if item.get("property")
    ]
    basis: list[str] = []
    for item in profile.get("requirements", []):
        for value in item.get("allowed_value_basis") or []:
            if value not in basis:
                basis.append(str(value))
    return requirements, basis


def recompute_status(events: list[dict[str, Any]]) -> str:
    """イベント列から状態を再計算する（run.json と突き合わせる監査用）。"""
    status = "draft"
    for event in events:
        kind = event.get("type")
        if kind == "plan.proposed":
            status = "running"
        elif kind == "run.finished":
            status = str((event.get("data") or {}).get("status") or "succeeded")
    return status


def load_run(settings: Settings, run_id: str) -> Run:
    path = settings.store.run_path(run_id)
    if not path.exists():
        raise RunError(f"run not found: {run_id}")
    return Run.model_validate(load_json(path))


def list_runs(settings: Settings) -> list[Run]:
    runs = []
    for path in sorted(settings.store.runs_dir.glob("*/run.json")):
        try:
            runs.append(Run.model_validate(load_json(path)))
        except (OSError, ValueError, DataError):
            continue
    return sorted(runs, key=lambda run: run.created_at, reverse=True)


__all__ = [
    "RunAborted",
    "RunEngine",
    "RunError",
    "RunPaused",
    "ToolError",
    "list_runs",
    "load_run",
    "recompute_status",
]
