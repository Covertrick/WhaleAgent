"""通道无关的一轮对话：打开 Run → 冻结 Policy → 同一个 Engine → 收口。

QQ 与 Web 都走这里。两条通道的差别只在 ``tools`` / ``system`` / ``history``
的来源，执行器、账本、策略冻结和失败语义完全相同——这样新增通道不会
长出一条会分叉的运行时。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from agent.application.workflow import run_project_sync
from agent.core.loop import agent_loop
from agent.harness.adapters import HarnessExecutorAdapter
from agent.harness.effect import RunStatus
from agent.harness.runtime import get_runtime
from agent.harness.store import RunRecord


@dataclass
class TurnSpec:
    channel: str
    user_id: str
    text: str
    history: list[dict]
    tools: list[dict]
    handlers: dict[str, Callable[..., str]]
    system: str
    group_id: str | None = None
    active_request: str = ""
    max_rounds: int = 6
    project_sync: bool = False
    require_contract: bool = True

    def __post_init__(self) -> None:
        if not self.active_request:
            self.active_request = self.text


def drain_notices(channel: str, user_id: str, group_id: str | None) -> list[str]:
    """取走上次崩溃遗留的 UNKNOWN 说明。"""
    return get_runtime().consume_notices(channel, user_id, group_id)


def open_turn(spec: TurnSpec) -> RunRecord:
    """只开 Run，不调模型。需要先把 run_id 返回给前端时用这个。"""
    return get_runtime().start_run(
        channel=spec.channel,
        user_id=spec.user_id,
        group_id=spec.group_id,
        text=spec.text,
        require_contract=spec.require_contract,
    )


def execute_turn(run: RunRecord, spec: TurnSpec) -> str:
    """在已经打开的 Run 上跑完一轮，返回最终回复。"""
    runtime = get_runtime()
    executor = HarnessExecutorAdapter(spec.handlers)
    messages: list[dict] = [
        {"role": "system", "content": spec.system},
        *[dict(item) for item in spec.history],
        {"role": "user", "content": spec.text},
    ]

    def system_provider(_messages: list) -> str:
        return spec.system

    try:
        if spec.project_sync:
            runtime.bind_policy(run, "egaa", "2")
            report = run_project_sync(executor, user_text=spec.text, mode="live")
            reply = report.reply
        else:
            runtime.bind_policy(run, "react", "1")
            reply = agent_loop(
                messages,
                active_request=spec.active_request,
                tools=spec.tools,
                handlers=spec.handlers,
                system_provider=system_provider,
                use_mcp=False,
                extract_memory=False,
                todo_reminder=False,
                max_rounds=spec.max_rounds,
                executor=executor,
            )
    except Exception as e:
        runtime.finish(run, status=RunStatus.FAILED, error=str(e))
        raise
    text = (reply or "").strip() or "（空回复）"
    runtime.finish(run, status=RunStatus.SUCCEEDED, reply=text)
    return text


def run_turn(spec: TurnSpec) -> str:
    return execute_turn(open_turn(spec), spec)
