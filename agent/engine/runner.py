"""唯一的 Agent 步骤循环。策略决定下一步，执行器做副作用。

每一步都写进 trace（``agent.observability.trace_store``），三条入口
（QQ / Coding CLI / 评测）共用同一个记录格式。没有 Run 时 trace 用独立 id，
因此不会因为没有账本而看不到过程。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from agent.engine.events import StepDecision, ToolCall


@dataclass
class EngineResult:
    text: str
    termination: str
    decisions: list[dict] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    rounds: int = 0
    policy_name: str = ""
    policy_version: str = ""


class StepPolicy:
    """同步策略。next_step 不执行外部工具。"""

    pool_handlers: dict[str, Any]

    def next_step(self) -> StepDecision:
        raise NotImplementedError

    def on_result(self, call: ToolCall, content: str) -> None:
        return None

    def on_turn_finished(self) -> None:
        return None

    def apply_replan(self, decision: StepDecision) -> None:
        return None


_TERMINAL_STATUS = {
    "GOAL_MET": "succeeded",
    "STOP": "succeeded",
    "UNVERIFIED": "unknown",
    "UNKNOWN": "unknown",
    "REPLAN_FAILED": "failed",
    "WRITE_FAILED": "failed",
    "REPAIR_FAILED": "failed",
    "EXCEPTION": "failed",
    "MAX_ROUNDS": "max_rounds",
}


def _inject_ledger_status(policy: StepPolicy) -> None:
    """把「账本状态」以只读回调交给策略，避免策略直接 import harness。"""

    if getattr(policy, "ledger_status", None) is not None:
        return

    def _status(tool: str) -> str:
        try:
            from agent.harness.runtime import current_run

            run = current_run()
        except Exception:
            return ""
        if run is None:
            return ""
        for intent in reversed(getattr(run, "intents", []) or []):
            if intent.skill == tool:
                return str(intent.status or "")
        return ""

    def _intents() -> list[dict]:
        try:
            from agent.harness.runtime import current_run

            run = current_run()
        except Exception:
            return []
        if run is None:
            return []
        return [
            {
                "intent_id": intent.intent_id,
                "skill": intent.skill,
                "status": intent.status,
            }
            for intent in run.intents
        ]

    policy.ledger_status = _status
    policy.ledger_intents = _intents


def _status_for(termination: str) -> str:
    return _TERMINAL_STATUS.get(str(termination or ""), "incomplete")


def _context_chars(policy: StepPolicy) -> int:
    messages = getattr(policy, "messages", None)
    if not isinstance(messages, list):
        return 0
    try:
        return len(json.dumps(messages, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return 0


def _run_channel() -> str:
    try:
        from agent.harness.runtime import current_run

        run = current_run()
        return run.channel if run is not None else ""
    except Exception:
        return ""


def _plan_snapshot(policy: StepPolicy) -> list[dict] | None:
    """EGAA 的计划图；ReAct 没有这个属性，返回 None 不记。"""
    nodes = getattr(policy, "nodes", None)
    if not isinstance(nodes, list) or not nodes:
        return None
    rows: list[dict] = []
    for node in nodes:
        node_id = getattr(node, "id", "")
        if not node_id:
            continue
        rows.append(
            {
                "id": str(node_id),
                "action": str(getattr(node, "action", "")),
                "depends_on": list(getattr(node, "depends_on_nodes", []) or []),
                "requires_evidence": list(getattr(node, "requires_evidence", []) or []),
                "irreversible": bool(getattr(node, "irreversible", False)),
            }
        )
    return rows or None


def _tool_outcome(content: str) -> str:
    text = str(content or "")
    if text.startswith("UNKNOWN:"):
        return "unknown"
    if text.startswith(("Error:", "沙箱拒绝", "precondition", "postcondition")):
        return "failed"
    return "succeeded"


def _intent_view(tool: str) -> dict | None:
    """把最近一次同技能 intent 的账本状态带给轨迹。"""
    try:
        from agent.harness.runtime import current_run

        run = current_run()
        if run is None:
            return None
        for intent in reversed(run.intents):
            if intent.skill != tool:
                continue
            return {
                "status": intent.status,
                "effect_class": intent.effect_class,
                "recovery": intent.recovery,
                "version": intent.version,
            }
    except Exception:
        return None
    return None


def run_engine(
    policy: StepPolicy,
    executor,
    *,
    max_rounds: int | None = 8,
    channel: str = "",
) -> EngineResult:
    from agent.observability import trace_store

    decisions: list[dict] = []
    tool_calls: list[dict] = []
    rounds = 0
    policy_name = str(getattr(policy, "policy_name", "") or type(policy).__name__)
    policy_version = str(getattr(policy, "policy_version", "1"))
    if not hasattr(policy, "pool_handlers"):
        policy.pool_handlers = {}

    _inject_ledger_status(policy)
    writer = trace_store.current_trace()
    trace_channel = channel or _run_channel()
    if writer is None and trace_store.enabled() and trace_channel:
        # 只有 QQ（有 Run）或显式给了 channel 的入口才落轨迹，
        # 评测和单测默认不产生文件。
        writer = trace_store.ensure_trace(
            channel=trace_channel,
            text=str(getattr(policy, "active_request", "") or ""),
            policy=f"{policy_name}@{policy_version}",
        )
    if writer is not None:
        writer.begin()
        from agent.policies.contract import PolicyContractError, contract_for

        try:
            contract = contract_for(policy)
        except PolicyContractError as exc:
            trace_store.emit("policy.invalid", error=str(exc))
        else:
            trace_store.emit("policy.frozen", **contract)
        plan = _plan_snapshot(policy)
        if plan is not None:
            trace_store.emit("plan.snapshot", nodes=plan, rounds=0)

    reply_text = ""
    termination = "EXCEPTION"

    def _result(text: str, reason: str) -> EngineResult:
        nonlocal reply_text, termination
        reply_text = text or ""
        termination = reason or "STOP"
        return EngineResult(
            text=text,
            termination=termination,
            decisions=decisions,
            tool_calls=tool_calls,
            rounds=rounds,
            policy_name=policy_name,
            policy_version=policy_version,
        )

    try:
        while True:
            if max_rounds is not None and rounds >= max_rounds:
                return _result(
                    _answer(policy, "处理轮次过多，请把问题拆短一点再试。"),
                    "MAX_ROUNDS",
                )
            rounds += 1
            trace_store.emit("step.start", round=rounds)

            started = time.monotonic()
            decision = policy.next_step()
            latency_ms = int((time.monotonic() - started) * 1000)

            usage = (
                writer.drain_usage()
                if writer is not None
                else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}
            )
            context_chars = _context_chars(policy)
            trace_store.observe_context_size(context_chars)
            trace_store.emit(
                "model.step",
                round=rounds,
                latency_ms=latency_ms,
                llm_calls=int(usage.get("calls") or 0),
                usage=usage,
                context_chars=context_chars,
            )

            record = {
                "kind": decision.kind,
                "reason_codes": list(decision.reason_codes),
                "answer": decision.answer,
                "tools": [call.name for call in decision.tool_calls],
                **{key: value for key, value in decision.meta.items() if key != "handlers"},
            }
            decisions.append(record)
            trace_store.emit(
                "decision",
                round=rounds,
                kind=decision.kind,
                reason_codes=list(decision.reason_codes),
                tools=[call.name for call in decision.tool_calls],
                answer_chars=len(decision.answer or ""),
                meta={k: v for k, v in decision.meta.items() if k != "handlers"},
            )

            if decision.kind in {"STOP", "RECOVER"}:
                reason = decision.reason_codes[0] if decision.reason_codes else decision.kind
                return _result(decision.answer or _answer(policy, ""), reason)
            if decision.kind == "REPLAN":
                policy.apply_replan(decision)
                continue
            for call in decision.tool_calls:
                trace_store.emit(
                    "tool.start",
                    round=rounds,
                    tool=call.name,
                    call_id=call.call_id,
                    args=dict(call.arguments),
                )
                if writer is not None:
                    writer.count_tool()
                call_started = time.monotonic()
                content = _execute(policy, executor, call)
                content = "" if content is None else str(content)
                trace_store.emit(
                    "tool.end",
                    round=rounds,
                    tool=call.name,
                    call_id=call.call_id,
                    outcome=_tool_outcome(content),
                    latency_ms=int((time.monotonic() - call_started) * 1000),
                    result_chars=len(content),
                    result_preview=content,
                    intent=_intent_view(call.name),
                )
                tool_calls.append(
                    {"tool": call.name, "arguments": dict(call.arguments), "content": content}
                )
                policy.on_result(call, content)
            if decision.tool_calls:
                policy.on_turn_finished()
    except BaseException as exc:
        trace_store.emit("run.error", error=f"{type(exc).__name__}: {exc}")
        termination = "EXCEPTION"
        raise
    finally:
        if writer is not None:
            writer.end(
                status=_status_for(termination),
                termination=termination,
                reply=reply_text,
                rounds=rounds,
            )
            trace_store.release_if_finished(writer)


def _execute(policy: StepPolicy, executor, call: ToolCall) -> str:
    if executor is None:
        from agent.core.loop import execute_tool

        return execute_tool(
            call.name,
            dict(call.arguments),
            policy.pool_handlers,
            tool_call_id=call.call_id,
        )
    bind = getattr(executor, "bind_call", None)
    if callable(bind):
        bind(call.call_id or "", policy.pool_handlers)
    result = executor.execute(call.name, dict(call.arguments))
    if isinstance(result, dict):
        content = result.get("content")
        return "" if content is None else str(content)
    return "" if result is None else str(result)


def _answer(policy: StepPolicy, fallback: str) -> str:
    text = getattr(policy, "last_text", None)
    if isinstance(text, str) and text.strip():
        return text.strip()
    return fallback
