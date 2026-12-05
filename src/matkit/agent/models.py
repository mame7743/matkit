"""エージェント実行（Run）モデル。

`docs/12-agent-first-design.md` の A0。Run は「目標 → 計画 → 行動 → 観察 → 判断」を
`runs/<id>/run.json`（要約）と `events.jsonl`（追記のみ）に残す。

この層は**行動の選択と記録**だけを持ち、抽出・正規化・検証のロジックは持たない。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from matkit.models import Open, Strict, utc_now

RUN_SCHEMA_VERSION = "0.1.0-draft"

RunStatus = Literal[
    "draft",
    "running",
    "awaiting_human",
    "paused",
    "succeeded",
    "failed",
    "aborted",
]
StepStatus = Literal["pending", "running", "succeeded", "failed", "skipped", "awaiting_human"]
ActionStatus = Literal["started", "succeeded", "failed", "denied"]
ToolCategory = Literal["read", "write", "network", "external", "human"]
AgentKind = Literal["scripted", "external", "llm"]
NetworkPolicy = Literal["deny", "adopted_only"]


class Budget(Strict):
    """Run 全体の取得回数などの上限。0 は「取得しない」。"""

    fetches: int = Field(default=0, ge=0)


class RunPolicy(Strict):
    """Run の実行ポリシー。

    承認が要る操作は `approve` / `human` とし、エージェントは実行できない。
    """

    network: NetworkPolicy = "deny"
    write: Literal["auto"] = "auto"
    export: Literal["approve"] = "approve"
    #: 結果案を出した後に人の確認を挟むか（A1 の承認インボックス）
    report: Literal["auto", "human"] = "auto"
    budget: Budget = Field(default_factory=Budget)


class Goal(Strict):
    """何を決めたいか。プロファイルから写した要求を Run 自身に持たせる。"""

    profile_id: str
    profile_revision: int = 1
    material_key: str | None = None
    requirements: list[str] = Field(default_factory=list)
    allowed_value_basis: list[str] = Field(default_factory=list)
    policy: RunPolicy = Field(default_factory=RunPolicy)


class AgentInfo(Strict):
    kind: AgentKind = "scripted"
    name: str = "matkit-scripted"
    version: str = "0.1.0"


class Step(Strict):
    id: str
    title: str
    status: StepStatus = "pending"
    actions: list[str] = Field(default_factory=list)
    detail: str | None = None


class ActionRecord(Strict):
    """ツール 1 回の呼び出し。`output` が Observation（主張の唯一の根拠）。"""

    id: str
    tool: str
    category: ToolCategory
    status: ActionStatus = "started"
    arguments: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] | None = None
    error: dict[str, str] | None = None
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
    duration_ms: int | None = None


class PendingApproval(Strict):
    """人の判断待ち。UI の承認インボックスに出す。"""

    id: str
    kind: str
    summary: str
    requested_at: datetime = Field(default_factory=utc_now)


class DecisionRecord(Strict):
    """人の判断（A0 では記録のみ。採用は A2）。"""

    id: str
    scope: str
    verdict: str
    reason: str
    at: datetime = Field(default_factory=utc_now)


class Run(Open):
    """1 回の調査。`events.jsonl` と組で保存する。"""

    schema_version: str = RUN_SCHEMA_VERSION
    run_id: str
    status: RunStatus = "draft"
    goal: Goal
    agent: AgentInfo = Field(default_factory=AgentInfo)
    steps: list[Step] = Field(default_factory=list)
    actions: list[ActionRecord] = Field(default_factory=list)
    decisions: list[DecisionRecord] = Field(default_factory=list)
    pending: PendingApproval | None = None
    artifacts: dict[str, str] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    error: dict[str, str] | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    # --- 参照 ---
    def step(self, step_id: str) -> Step:
        for step in self.steps:
            if step.id == step_id:
                return step
        raise KeyError(step_id)

    def action(self, action_id: str) -> ActionRecord:
        for action in self.actions:
            if action.id == action_id:
                return action
        raise KeyError(action_id)

    def next_action_id(self) -> str:
        return f"a{len(self.actions) + 1}"

    def summary(self) -> dict[str, Any]:
        """CLI / UI 向けの要約（詳細は events と成果物）。"""
        return {
            "run_id": self.run_id,
            "status": self.status,
            "profile_id": self.goal.profile_id,
            "material_key": self.goal.material_key,
            "agent": self.agent.model_dump(mode="json"),
            "policy": self.goal.policy.model_dump(mode="json"),
            "steps": [
                {"id": step.id, "title": step.title, "status": step.status, "detail": step.detail}
                for step in self.steps
            ],
            "actions": [
                {
                    "id": action.id,
                    "tool": action.tool,
                    "category": action.category,
                    "status": action.status,
                    "error": action.error,
                }
                for action in self.actions
            ],
            "artifacts": dict(self.artifacts),
            "pending": self.pending.model_dump(mode="json") if self.pending else None,
            "decisions": [decision.model_dump(mode="json") for decision in self.decisions],
            "notes": list(self.notes),
            "error": self.error,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }
