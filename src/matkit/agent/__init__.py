"""エージェント実行（Run）。

`matkit run` はこのパッケージの Run エンジンと内蔵エージェントを使う。
設計は `docs/12-agent-first-design.md`（A0）、ツールは `agent.tools`。
"""

from matkit.agent.models import RUN_SCHEMA_VERSION, AgentInfo, Goal, Run, RunPolicy, Step
from matkit.agent.run import RunEngine, RunError, list_runs, load_run, recompute_status
from matkit.agent.tools import TOOLS, tool_names

__all__ = [
    "RUN_SCHEMA_VERSION",
    "TOOLS",
    "AgentInfo",
    "Goal",
    "Run",
    "RunEngine",
    "RunError",
    "RunPolicy",
    "Step",
    "list_runs",
    "load_run",
    "recompute_status",
    "tool_names",
]
