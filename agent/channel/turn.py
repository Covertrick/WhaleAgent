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
    run = get_runtime().start_run(
        channel=spec.channel,
        user_id=spec.user_id,
        group_id=spec.group_id,
        text=spec.text,
        require_contract=spec.require_contract,
    )
    _freeze_memory(run)
    return run


def _freeze_memory(run) -> None:
    """Run 启动时冻结 Memory 版本（只读；没有 Dreaming 库就跳过）。"""
    try:
        from pathlib import Path

        from agent.config import MEMORY_DIR
        from agent.memory.dreaming import versions
        from agent.memory.dreaming.transcripts import TranscriptStore

        db = Path(MEMORY_DIR) / "dreaming.db"
        if not db.is_file():
            return
        cursor = TranscriptStore(db).get_meta(f"cursor:{run.user_id}")
        run.memory_snapshot = versions.freeze(
            db, run.user_id, transcript_cursor=cursor
        )
        get_runtime().store.save(run)
        latest = versions.freeze(db, run.user_id)
        versions.record_injection(
            db,
            run.run_id,
            run.user_id,
            version_id=str(latest.get("injected_context_version") or ""),
            token_count=0,
        )
        from agent.memory.dreaming import scheduler

        scheduler.maybe_schedule(run, db_path=db)
    except Exception:
        return


def _orchestrator_enabled() -> bool:
    """QQ_ORCHESTRATOR=1 时走统一 Agent Loop；默认关，保证可回退。"""
    import os

    raw = (os.getenv("QQ_ORCHESTRATOR") or "0").strip().lower()
    return raw in ("1", "on", "true", "yes")


def _execute_orchestrated(run, spec: TurnSpec) -> str:
    """在已有的 Harness Run 里跑 Orchestrator：账本、幂等、恢复语义都不变。"""
    from agent.orchestrator import Orchestrator, get_store

    runtime = get_runtime()
    orchestrator = Orchestrator(store=get_store())
    base_system = spec.system or ""

    def system_builder(block: str) -> str:
        return f"{base_system}\n\n{block}" if block else base_system

    try:
        # 策略冻结与账本写入都走 runtime；Orchestrator 只负责编排
        runtime.bind_policy(run, "react", "1")
        with runtime.activate(run):
            outcome = orchestrator.run_turn(
                task_id=f"task:{run.session_key}",
                text=spec.text,
                history=list(spec.history),
                tools=spec.tools,
                handlers=spec.handlers,
                system_builder=system_builder,
                max_rounds=spec.max_rounds,
                channel=spec.channel,
                executor=HarnessExecutorAdapter(spec.handlers),
                run=run,
            )
    except Exception as e:
        runtime.finish(run, status=RunStatus.FAILED, error=str(e))
        raise
    text = (outcome.reply or "").strip() or "（空回复）"
    status = RunStatus.SUCCEEDED if outcome.success else RunStatus.FAILED
    runtime.finish(run, status=status, reply=text, error="" if outcome.success else "orchestrator_unsuccessful")
    return text


def execute_turn(run: RunRecord, spec: TurnSpec) -> str:
    """在已经打开的 Run 上跑完一轮，返回最终回复。

    ``project_sync``（EGAA 计划流程）暂时仍走旧路径：Orchestrator 目前只实现
    单步 ReAct 编排，直接接管会丢掉 EGAA 的证据槽语义。等移植后再一起切。
    """
    if _orchestrator_enabled() and not spec.project_sync:
        return _execute_orchestrated(run, spec)
    return _execute_legacy(run, spec)


def _execute_legacy(run: RunRecord, spec: TurnSpec) -> str:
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
