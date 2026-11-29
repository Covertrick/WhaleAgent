"""统一的 Agent Loop：显式阶段 + 单一 TaskState。

当前（S2）只做骨架，接进 CLI，不改 QQ/Web。每个阶段：

    understand → state → retrieval → context → engine → outcome

- 状态只有一份：``agent.state.store.TaskStateStore``，会话级抽取器只作为
  「文本 → 事实」的适配器，提交后以协议快照为准；
- 每个阶段写 ``stage.start`` / ``stage.end`` 事件，便于控制台按阶段展示；
- ``retrieval`` / ``tool_select`` 在 S2 里是显式占位（payload 标 ``skipped``），
  不假装已经接上；S3 再填实现。
"""

from __future__ import annotations

import os
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from typing import Any, Callable, Iterator

from agent.compaction.tokens import count_text
from agent.core.coding_executor import CodingExecutorAdapter
from agent.engine.runner import run_engine
from agent.memory import session_state
from agent.memory.state_engine import TaskState as EngineState
from agent.observability import trace_store
from agent.policies.react import ReActPolicy
from agent.state.protocol import (
    ConstraintSlot,
    ExecutionPlan,
    FactSlot,
    SupersededRecord,
    TaskState,
)
from agent.state.store import TaskStateStore
from agent.tools.routing_executor import RoutingExecutor
from agent.tools.runtime_specs import build_specs

STAGES = (
    "understand",
    "state",
    "retrieval",
    "context",
    "plan",
    "tool_select",
    "engine",
    "outcome",
)


_STORE: TaskStateStore | None = None


def get_store() -> TaskStateStore:
    """进程内单例：QQ/Web 的会话任务状态要跨轮存活。

    生产路径落到 ``harness/obs/``（state/*.jsonl 与 events/*.jsonl），
    重启后按快照重建历史；读不到目录时退化为纯内存。
    """
    global _STORE
    if _STORE is None:
        try:
            from agent.harness.store import harness_root

            _STORE = TaskStateStore(persist_dir=harness_root() / "obs")
        except Exception:
            _STORE = TaskStateStore()
    return _STORE


def reset_store() -> None:
    """测试用：清掉单例，避免跨用例串状态。"""
    global _STORE
    _STORE = None


def _current_run():
    """仅供通道层显式传入；Orchestrator 不再从上下文里嗅探 Run。"""
    try:
        from agent.harness.runtime import current_run

        return current_run()
    except Exception:
        return None


@dataclass(frozen=True)
class Features:
    """集成件的开关，供基线消融使用。默认全开。"""

    state: bool = True
    plan: bool = True
    routing: bool = True


@dataclass
class TurnOutcome:
    task_id: str
    trace_id: str
    reply: str
    state_version: int
    rounds: int = 0
    termination: str = "STOP"
    success: bool = False
    state_changed: bool = False
    context_tokens: int = 0


def _adapt(engine_state: EngineState) -> tuple[tuple[FactSlot, ...], tuple[ConstraintSlot, ...], tuple[SupersededRecord, ...]]:
    """把会话抽取器的内部状态适配成协议快照。"""
    facts = tuple(
        FactSlot(
            key=slot.key,
            value=slot.value,
            scope=slot.scope,
            status=slot.status if slot.status in ("active", "superseded", "stale") else "active",
            confidence=1.0,
            provenance=f"turn:{slot.turn}",
            valid_from="",
            valid_to=None,
            revision=1,
        )
        for slot in engine_state.facts.values()
    )
    constraints = tuple(
        ConstraintSlot(
            key=slot.key,
            value=slot.value,
            polarity=slot.polarity,
            scope=slot.scope,
            provenance=f"turn:{slot.turn}",
            status="active" if slot.status == "active" else "withdrawn",
        )
        for slot in engine_state.constraints
    )
    superseded = tuple(
        SupersededRecord(
            key=str(item.get("key") or ""),
            value=str(item.get("value") or ""),
            scope=str(item.get("scope") or item.get("to_scope") or ""),
            reason=str(item.get("reason") or ""),
            at_version=int(item.get("turn") or 0),
        )
        for item in engine_state.superseded
    )
    return facts, constraints, superseded


def _reason(changed: Any) -> str:
    parts: list[str] = []
    if changed.added:
        parts.append("added:" + ",".join(changed.added))
    if changed.updated:
        parts.append("updated:" + ",".join(changed.updated))
    if changed.rescoped:
        parts.append("rescoped:" + ",".join(changed.rescoped))
    if changed.superseded:
        parts.append("superseded:" + ",".join(changed.superseded))
    if changed.constraints:
        parts.append("constraints:" + ",".join(changed.constraints))
    return "; ".join(parts)[:200] or "no_change"


class Orchestrator:
    """一个 Run 一条 Loop。模块之间只通过 TaskState 快照与 DecisionContext 交互。"""

    def __init__(self, *, store: TaskStateStore | None = None) -> None:
        self.store = store or TaskStateStore()
        self._plans: dict[str, ExecutionPlan] = {}
        # 每个任务一份：不可逆结果未知后的工具封禁要跨轮、跨重启存活
        self._blocked: dict[str, set[str]] = {}
        self._blocked_path: str = ""
        # 有界 ReAct 回退：连续失效达到阈值后停用计划，不再重规划
        self._plan_failures: dict[str, int] = {}
        self._plan_disabled: dict[str, bool] = {}
        self.plan_fallback_after = 2

    def _blocked_for(self, task_id: str) -> set[str]:
        cached = self._blocked.get(task_id)
        if cached is not None:
            return cached
        path = ""
        try:
            from agent.harness.store import harness_root

            path = str(harness_root() / "obs" / "blocked.json")
        except Exception:
            path = ""
        if path:
            from agent.tools.blocked import PersistentBlockedSet

            blocked: set[str] = PersistentBlockedSet(path, task_id)
        else:
            blocked = set()
        self._blocked[task_id] = blocked
        return blocked

    # —— 阶段 ——
    @contextmanager
    def _stage(self, name: str) -> Iterator[dict]:
        started = time.monotonic()
        trace_store.emit("stage.start", stage=name)
        info: dict[str, Any] = {}
        try:
            yield info
        except Exception as exc:
            trace_store.emit(
                "stage.end",
                stage=name,
                ok=False,
                duration_ms=int((time.monotonic() - started) * 1000),
                error=f"{type(exc).__name__}: {exc}",
            )
            raise
        trace_store.emit(
            "stage.end",
            stage=name,
            ok=True,
            duration_ms=int((time.monotonic() - started) * 1000),
            **info,
        )

    # —— 状态 ——
    def _ensure_task(self, task_id: str, goal: str) -> TaskState:
        if self.store.exists(task_id):
            return self.store.load(task_id)
        return self.store.create(task_id, goal)

    def _apply_state(self, task_id: str, text: str) -> tuple[TaskState, bool]:
        engine = session_state.engine_for(f"orchestrator:{task_id}")
        result = engine.ingest(text)
        current = self.store.load(task_id)
        if not result.changed:
            return current, False
        facts, constraints, superseded = _adapt(engine.state)
        candidate = current.derive(
            updated_by="state_engine",
            reason=_reason(result),
            facts=facts,
            constraints=constraints,
            superseded=superseded,
            goal=current.goal or text[:120],
        )
        return self.store.commit(candidate, expected_version=current.version), True

    # —— 世界状态：给前置校验用 ——
    def _world(self, task_id: str) -> set[str]:
        state = self.store.load(task_id)
        return set(state.active_facts().keys()) | set(state.completed_actions)

    def _note_action(self, task_id: str, tool: str) -> None:
        """工具成功后写回状态：``did:<tool>``。这是 ExecutionResult → State 的最小闭环。"""
        try:
            current = self.store.load(task_id)
        except KeyError:
            return
        done = tuple(dict.fromkeys((*current.completed_actions, f"did:{tool}")))
        if done == current.completed_actions:
            return
        self.store.commit(
            current.derive(
                updated_by="runtime", reason=f"tool_ok:{tool}", completed_actions=done
            ),
            expected_version=current.version,
        )

    # —— 计划：版本 + 失效 ——
    def _make_plan(self, task: TaskState, *, cause: str, text: str = "") -> ExecutionPlan:
        """计划依赖当前仍有效的事实。粒度是「全部有效事实」——没有真实 Planner
        之前无法知道每一步具体依赖哪条，宁可粗也不能漏。"""
        plan = ExecutionPlan(
            plan_id=f"plan_{uuid.uuid4().hex[:8]}",
            task_state_version=task.version,
            dependencies=tuple(sorted(task.active_facts().keys())),
            steps=tuple(task.pending_actions) or ("respond",),
        )
        if os.getenv("QQ_PLAN_NODES", "").strip().lower() in ("1", "on", "true", "yes"):
            from agent.algorithms.planner_v3 import compile_task
            from agent.algorithms.spec_from_task import spec_from_task

            spec = spec_from_task(text or task.goal or "", task.active_facts().keys())
            if spec is not None:
                nodes = compile_task(spec)
                payload = tuple(asdict(node) for node in nodes)
                plan = replace(plan, nodes=payload)
                trace_store.emit(
                    "plan.snapshot", nodes=list(payload), rounds=0, source="spec_from_task"
                )
        self._plans[task.task_id] = plan
        trace_store.emit(
            "plan.created",
            plan_id=plan.plan_id,
            task_state_version=plan.task_state_version,
            dependencies=len(plan.dependencies),
            cause=cause,
        )
        return plan

    def _ensure_plan(self, task_id: str, task: TaskState, text: str = "") -> tuple[ExecutionPlan, bool]:
        """有旧计划就先校验；失效则写事件并重建。"""
        current = self._plans.get(task_id)
        if current is None:
            return self._make_plan(task, cause="initial", text=text), False
        checked = self.store.validate_plan(current, task_id)
        if checked.status == "active":
            if not checked.nodes:
                import os as _os

                if _os.getenv("QQ_PLAN_NODES", "").strip().lower() in (
                    "1",
                    "on",
                    "true",
                    "yes",
                ):
                    from agent.algorithms.planner_v3 import compile_task
                    from agent.algorithms.spec_from_task import spec_from_task

                    spec = spec_from_task(
                        text or task.goal or "", task.active_facts().keys()
                    )
                    if spec is not None:
                        payload = tuple(asdict(node) for node in compile_task(spec))
                        checked = replace(checked, nodes=payload)
                        trace_store.emit(
                            "plan.snapshot",
                            nodes=list(payload),
                            rounds=0,
                            source="spec_from_task",
                        )
            self._plans[task_id] = checked
            return checked, False
        trace_store.emit(
            "plan.invalidated",
            plan_id=current.plan_id,
            reason=checked.invalidated_by,
            from_version=current.task_state_version,
            to_version=task.version,
        )
        failures = self._plan_failures.get(task_id, 0) + 1
        self._plan_failures[task_id] = failures
        from agent.algorithms.v3 import should_fallback

        fallback, why = should_fallback(
            failures,
            max_attempts=self.plan_fallback_after,
            last_error=str(checked.invalidated_by or ""),
        )
        if fallback:
            self._plan_disabled[task_id] = True
            trace_store.emit(
                "plan.fallback",
                reason=why,
                failures=failures,
                from_plan=current.plan_id,
                mode="react",
            )
            return current, True
        return self._make_plan(task, cause="replan", text=text), True

    # —— 主循环 ——
    def run_turn(
        self,
        *,
        task_id: str,
        text: str,
        history: list[dict] | None = None,
        tools: list[dict] | None = None,
        handlers: dict | None = None,
        system_builder: Callable[[str], str] | None = None,
        max_rounds: int = 6,
        channel: str = "cli",
        executor: Any = None,
        trace_id: str | None = None,
        features: "Features | None" = None,
        specs_override: Any = None,
        run: Any = None,
    ) -> TurnOutcome:
        features = features or Features()
        task = self._ensure_task(task_id, text)
        if trace_id is None and run is not None:
            # 通道入口已经有 Harness Run：复用它的 id，别再开一条轨迹
            trace_id = run.run_id
            channel = run.channel or channel
        writer = trace_store.start_trace(
            trace_id=trace_id or f"trace_{uuid.uuid4().hex[:12]}",
            channel=channel,
            text=text,
            policy="react@1",
        )
        writer.begin()
        reply = ""
        rounds = 0
        termination = "STOP"
        success = False
        context_tokens = 0
        changed = False
        try:
            with self._stage("understand"):
                # S2：意图/目标抽取就是「用当前文本建/更新任务目标」
                if not task.goal:
                    task = self.store.commit(
                        task.derive(updated_by="orchestrator", reason="goal_from_input", goal=text[:120]),
                        expected_version=task.version,
                    )

            with self._stage("state") as info:
                if features.state:
                    task, changed = self._apply_state(task_id, text)
                    info["state_version"] = task.version
                    info["facts"] = len(task.active_facts())
                    info["constraints"] = len(task.constraint_tuples())
                else:
                    info["disabled"] = True
                    info["state_version"] = task.version

            with self._stage("retrieval") as info:
                # S3 接入；现在显式标记为跳过，不伪造结果
                info["skipped"] = "not_wired_until_S3"

            with self._stage("context") as info:
                block = _render_state(task) if features.state else ""
                system = (
                    system_builder(block)
                    if system_builder is not None
                    else _default_system(block)
                )
                messages = [
                    {"role": "system", "content": system},
                    *[dict(item) for item in (history or [])],
                    {"role": "user", "content": text},
                ]
                context_tokens = count_text(system)
                info["system_tokens"] = context_tokens

            with self._stage("plan") as info:
                if features.plan and not self._plan_disabled.get(task_id):
                    plan, invalidated = self._ensure_plan(task_id, task, text)
                    info["plan_id"] = plan.plan_id
                    info["plan_state_version"] = plan.task_state_version
                    info["dependencies"] = len(plan.dependencies)
                    info["invalidated_previous"] = invalidated
                elif self._plan_disabled.get(task_id):
                    info["plan_fallback"] = True
                else:
                    info["disabled"] = True

            with self._stage("tool_select") as info:
                specs = specs_override if specs_override is not None else build_specs()
                info["specs"] = len(specs)
                info["requires_configured"] = sum(
                    1 for spec in specs.values() if spec.requires
                )
                # 前置表默认空：真实链路不会凭空拦截；装配了 REQUIRES 才生效
                info["enforced"] = "executor"
                base_executor = (
                    executor if executor is not None else CodingExecutorAdapter()
                )
                if features.routing:
                    routing = RoutingExecutor(
                        base_executor,
                        specs=specs,
                        world_provider=lambda: self._world(task_id),
                        on_success=lambda tool: self._note_action(task_id, tool),
                        emit=trace_store.emit,
                        blocked=self._blocked_for(task_id),
                    )
                else:
                    routing = base_executor
                    info["routing_disabled"] = True

            with self._stage("engine") as info:
                policy = ReActPolicy(
                    messages,
                    active_request=text,
                    tools=tools,
                    handlers=handlers,
                    system_provider=lambda _m: system,
                    use_mcp=False,
                    extract_memory=False,
                    todo_reminder=False,
                )
                result = run_engine(
                    policy,
                    routing,
                    max_rounds=max_rounds,
                    channel=channel,
                )
                reply = (result.text or "").strip()
                rounds = result.rounds
                termination = result.termination
                info["rounds"] = rounds
                info["termination"] = termination
                info["tool_calls"] = len(getattr(routing, "calls", []))
                info["blocked"] = sorted(getattr(routing, "blocked", set()))
                # 执行期可能写过状态，重新读当前版本
                task = self.store.load(task_id)

            with self._stage("outcome") as info:
                success = bool(reply) and termination not in {
                    "MAX_ROUNDS",
                    "EXCEPTION",
                    "UNVERIFIED",
                }
                info["success"] = success
                if features.state and success and task.status == "active":
                    task = self.store.commit(
                        task.derive(updated_by="orchestrator", reason="turn_completed"),
                        expected_version=task.version,
                    )
                # 执行期可能改过事实；收口前再校验一次计划
                if features.plan and not self._plan_disabled.get(task_id):
                    plan, invalidated_after = self._ensure_plan(task_id, task, text)
                    info["plan_id"] = plan.plan_id
                    info["plan_invalidated_after_engine"] = invalidated_after
                elif self._plan_disabled.get(task_id):
                    info["plan_fallback"] = True
                else:
                    info["plan_disabled"] = True
        finally:
            writer.end(
                status="succeeded" if success else "failed",
                termination=termination,
                reply=reply,
                rounds=rounds,
            )
            trace_store.release_if_finished(writer)

        if history is not None and reply:
            history.append({"role": "assistant", "content": reply})

        return TurnOutcome(
            task_id=task_id,
            trace_id=writer.trace_id,
            reply=reply,
            state_version=task.version,
            rounds=rounds,
            termination=termination,
            success=success,
            state_changed=changed,
            context_tokens=context_tokens,
        )


def _render_state(task: TaskState) -> str:
    lines: list[str] = []
    facts = task.active_facts()
    constraints = task.constraint_tuples()
    if constraints:
        lines.append("不可违反：")
        lines.extend(
            f"- {'必须' if polarity > 0 else '禁止'} {key} = {value}"
            for key, value, polarity in constraints
        )
    if facts:
        lines.append("当前有效事实：")
        lines.extend(f"- {slot_id} = {value}" for slot_id, value in facts.items())
    if not lines:
        return ""
    return "当前任务状态（状态机维护；与历史冲突时以此为准）：\n" + "\n".join(lines)


def _default_system(block: str) -> str:
    base = "你是一个先读资料再动手的助手。"
    return f"{base}\n\n{block}" if block else base
