"""把工具选择与失败恢复插进真实执行链。

它是执行口的装饰器，不是第二套执行器：

    engine → RoutingExecutor → CodingExecutorAdapter/HarnessExecutorAdapter → handler

做三件事：

1. **前置校验**：spec 声明了 requires 而世界状态里没有，就不执行，返回
   ``precondition_missing:...``，让模型先去补前置（一跳前瞻在 prompt 层面完成）；
2. **失败分类**：把执行结果分成 succeeded / failed / unknown，映射到
   retry / alternative / prerequisite / stop；
3. **不可逆未知即封禁**：``stop`` 之后同一工具在本轮再调用会被直接拒绝，
   作为账本层「不可逆不重放」之外的第二道保险。

注意：默认 ``REQUIRES`` 为空，因此真实链路上不会凭空拦任何调用；
前置校验的能力由业务填表后启用。
"""

from __future__ import annotations

from typing import Any, Callable

from agent.tools.routing import ToolRouter, ToolSpec, recovery_plan

Emit = Callable[..., Any]


def classify_content(content: str) -> str:
    text = str(content or "")
    if text.startswith("UNKNOWN:"):
        return "unknown"
    if text.startswith(("Error:", "沙箱拒绝", "precondition", "postcondition")):
        return "failed"
    return "succeeded"


def _ledger_status(tool: str) -> str:
    """账本是执行真相；口语说明不能拿来判断成败。"""
    try:
        from agent.harness.runtime import current_run

        run = current_run()
        if run is None:
            return ""
        for intent in reversed(run.intents):
            if intent.skill == tool:
                return str(intent.status or "")
    except Exception:
        return ""
    return ""


def _failure_kind(content: str) -> str:
    text = str(content or "")
    if text.startswith("UNKNOWN:") or "超时" in text or "timeout" in text.lower():
        return "timeout"
    if text.startswith("precondition") or "precondition_missing" in text:
        return "precondition"
    return "error"


class RoutingExecutor:
    """执行口装饰器：选择校验 + 失败分类 + 不可逆封禁。"""

    def __init__(
        self,
        inner: Any,
        *,
        specs: dict[str, ToolSpec],
        world_provider: Callable[[], set[str]] | None = None,
        on_success: Callable[[str], None] | None = None,
        emit: Emit | None = None,
        blocked: set[str] | None = None,
    ) -> None:
        self.inner = inner
        self.specs = dict(specs)
        self.router = ToolRouter(list(self.specs.values())) if self.specs else None
        self.world_provider = world_provider
        self.on_success = on_success
        self.emit = emit
        # 跨轮共享：同一任务里一旦不可逆结果未知，后续轮次也不能重放
        self.blocked = blocked if blocked is not None else set()
        self.calls: list[dict] = []
        self._call_id = ""

    # 与内层执行口保持同签名
    def bind_call(self, call_id: str, handlers: dict | None = None) -> None:
        self._call_id = call_id or ""
        bind = getattr(self.inner, "bind_call", None)
        if callable(bind):
            bind(self._call_id, handlers)

    def _world(self) -> set[str]:
        if self.world_provider is None:
            return set()
        try:
            return set(self.world_provider())
        except Exception:
            return set()

    def _emit(self, type_: str, **fields: Any) -> None:
        if self.emit is None:
            return
        try:
            self.emit(type_, **fields)
        except Exception:
            pass

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        spec = self.specs.get(name)
        world = self._world()

        # 1) 前置不满足：不执行
        if spec is not None and spec.requires:
            missing = [item for item in spec.requires if item not in world]
            if missing:
                self._emit(
                    "tool.selected",
                    tool=name,
                    reason="prerequisite",
                    missing=missing,
                    executed=False,
                )
                return {
                    "content": (
                        f"precondition_missing:{','.join(missing)}；"
                        f"请先完成任务所需的前置步骤再调用 {name}"
                    )
                }

        # 2) 上一轮结果未知且不可逆：直接拒绝，不执行
        if name in self.blocked:
            self._emit(
                "recovery.selected",
                tool=name,
                action="blocked",
                reason="previous_unknown_irreversible",
            )
            return {
                "content": (
                    f"已阻止重复执行 {name}：上一次结果未知且该操作不可逆，"
                    "请先核验，不要重放"
                )
            }

        self._emit(
            "tool.selected",
            tool=name,
            reason="model_chosen",
            risk=spec.risk if spec else "unknown",
            cost=spec.cost if spec else 0.0,
            irreversible=spec.irreversible if spec else False,
            executed=True,
        )

        result = self.inner.execute(name, arguments or {})
        content = ""
        if isinstance(result, dict):
            content = str(result.get("content") or "")
        elif result is not None:
            content = str(result)

        outcome = classify_content(content)
        ledger = _ledger_status(name)
        if ledger == "unknown":
            outcome = "unknown"
        elif ledger == "failed":
            outcome = "failed"
        elif ledger == "succeeded":
            outcome = "succeeded"
        self.calls.append({"tool": name, "outcome": outcome, "call_id": self._call_id})
        if outcome == "succeeded":
            if self.router is not None:
                self.router.note_success(name)
            if self.on_success is not None:
                try:
                    self.on_success(name)
                except Exception:
                    pass
            return result if isinstance(result, dict) else {"content": content}

        kind = _failure_kind(content)
        if outcome == "unknown" and kind == "error":
            # 账本已判未知：按超时处理，不可逆即 stop
            kind = "timeout"
        plan = recovery_plan(kind, spec or ToolSpec(name))
        if self.router is not None:
            self.router.note_failure(name)
        if plan["action"] == "stop":
            self.blocked.add(name)
        self._emit(
            "recovery.selected",
            tool=name,
            action=plan["action"],
            kind=kind,
            irreversible=plan["irreversible"],
            note=plan["note"],
        )
        return result if isinstance(result, dict) else {"content": content}
