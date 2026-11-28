"""RoutingExecutor：前置校验、失败分类、不可逆封禁、状态回写。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.memory import session_state
from agent.observability import trace_store
from agent.orchestrator import Orchestrator
from agent.state.store import TaskStateStore
from agent.tools.routing import ToolSpec
from agent.tools.routing_executor import RoutingExecutor, classify_content


class _Inner:
    def __init__(self, content: str = "ok") -> None:
        self.content = content
        self.calls: list[str] = []

    def bind_call(self, call_id: str, handlers: dict | None = None) -> None:
        self.call_id = call_id

    def execute(self, name: str, args: dict) -> dict:
        self.calls.append(name)
        return {"content": self.content}


def _spec(name: str, *, requires=(), irreversible=False, effects=()) -> ToolSpec:
    return ToolSpec(
        name=name,
        effects=effects or (f"did:{name}",),
        requires=requires,
        cost=2.0,
        risk="high" if irreversible else "low",
        irreversible=irreversible,
    )


class ClassifyTests(unittest.TestCase):
    def test_prefixes(self) -> None:
        self.assertEqual(classify_content("UNKNOWN: maybe"), "unknown")
        self.assertEqual(classify_content("Error: boom"), "failed")
        self.assertEqual(classify_content("precondition 不满足"), "failed")
        self.assertEqual(classify_content("结果A"), "succeeded")
        self.assertEqual(classify_content(""), "succeeded")


class PreconditionTests(unittest.TestCase):
    def test_missing_precondition_blocks_execution(self) -> None:
        inner = _Inner()
        specs = {
            "write_vault_draft": _spec(
                "write_vault_draft", requires=("did:search_vault",), irreversible=True
            )
        }
        events: list[dict] = []
        executor = RoutingExecutor(
            inner,
            specs=specs,
            world_provider=lambda: set(),
            emit=lambda type_, **kw: events.append({"type": type_, **kw}),
        )
        result = executor.execute("write_vault_draft", {})
        self.assertIn("precondition_missing", result["content"])
        self.assertEqual(inner.calls, [])
        self.assertEqual(events[0]["reason"], "prerequisite")

    def test_executes_when_precondition_met(self) -> None:
        inner = _Inner()
        specs = {"write_vault_draft": _spec("write_vault_draft", requires=("did:search_vault",))}
        executor = RoutingExecutor(
            inner, specs=specs, world_provider=lambda: {"did:search_vault"}
        )
        result = executor.execute("write_vault_draft", {})
        self.assertEqual(result["content"], "ok")
        self.assertEqual(inner.calls, ["write_vault_draft"])


class RecoveryTests(unittest.TestCase):
    def test_irreversible_timeout_blocks_second_call(self) -> None:
        inner = _Inner("UNKNOWN: 超时")
        specs = {"schedule_reminder": _spec("schedule_reminder", irreversible=True)}
        events: list[dict] = []
        executor = RoutingExecutor(
            inner,
            specs=specs,
            emit=lambda type_, **kw: events.append({"type": type_, **kw}),
        )
        executor.execute("schedule_reminder", {"title": "x"})
        self.assertIn("schedule_reminder", executor.blocked)
        self.assertTrue(any(e.get("action") == "stop" for e in events))

        result = executor.execute("schedule_reminder", {"title": "x"})
        self.assertIn("已阻止重复执行", result["content"])
        self.assertEqual(inner.calls, ["schedule_reminder"])

    def test_reversible_error_is_not_blocked(self) -> None:
        inner = _Inner("Error: boom")
        specs = {"web_search": _spec("web_search")}
        executor = RoutingExecutor(inner, specs=specs)
        executor.execute("web_search", {})
        executor.execute("web_search", {})
        self.assertEqual(inner.calls, ["web_search", "web_search"])
        self.assertEqual(executor.blocked, set())

    def test_success_calls_back(self) -> None:
        seen: list[str] = []
        executor = RoutingExecutor(
            _Inner(), specs={"web_search": _spec("web_search")}, on_success=seen.append
        )
        executor.execute("web_search", {})
        self.assertEqual(seen, ["web_search"])


class RecordingInner(_Inner):
    pass


class LedgerTruthTests(unittest.TestCase):
    """账本状态优先于口语说明：UNKNOWN 不能因为文案像成功就被当成功。"""

    def _spec(self) -> dict:
        return {"schedule_reminder": _spec("schedule_reminder", irreversible=True)}

    def test_ledger_unknown_marks_stop(self) -> None:
        inner = _Inner("「schedule_reminder」不确定有没有做成，我不会自动再做一遍")
        events: list[dict] = []
        executor = RoutingExecutor(
            inner,
            specs=self._spec(),
            emit=lambda type_, **kw: events.append({"type": type_, **kw}),
        )
        with patch("agent.tools.routing_executor._ledger_status", lambda _tool: "unknown"):
            executor.execute("schedule_reminder", {})
        self.assertIn("schedule_reminder", executor.blocked)
        self.assertTrue(any(e.get("action") == "stop" for e in events))

    def test_ledger_success_wins_over_text(self) -> None:
        inner = _Inner("Error: 看起来像失败")
        executor = RoutingExecutor(inner, specs=self._spec())
        with patch("agent.tools.routing_executor._ledger_status", lambda _tool: "succeeded"):
            executor.execute("schedule_reminder", {})
        self.assertEqual(executor.blocked, set())


class OrchestratorIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)
        session_state.clear_all()

    def tearDown(self) -> None:
        trace_store._current.set(None)
        session_state.clear_all()
        cfg.QQ_RUNTIME = self._old
        self._tmp.cleanup()

    def test_successful_tool_updates_state_and_emits_events(self) -> None:
        replies = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "web_search", "arguments": '{"query": "x"}'},
                    }
                ],
            },
            {"role": "assistant", "content": "done"},
        ]
        tools = [
            {
                "type": "function",
                "function": {"name": "web_search", "parameters": {}},
            }
        ]
        orchestrator = Orchestrator(store=TaskStateStore())
        with patch(
            "agent.policies.react.model_step", lambda m, t=None, **k: replies.pop(0)
        ):
            outcome = orchestrator.run_turn(
                task_id="r1",
                text="搜一下",
                tools=tools,
                handlers={"web_search": lambda query="": "结果A"},
                max_rounds=4,
            )
        self.assertTrue(outcome.success)
        state = orchestrator.store.load("r1")
        self.assertIn("did:web_search", state.completed_actions)

        records = trace_store.read_trace(outcome.trace_id)["records"]
        types = [r["type"] for r in records]
        self.assertIn("tool.selected", types)
        self.assertIn("tool.end", types)

    def test_failed_irreversible_tool_emits_stop(self) -> None:
        replies = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "schedule_reminder",
                            "arguments": '{"title": "x"}',
                        },
                    }
                ],
            },
            {"role": "assistant", "content": "停了"},
        ]
        tools = [
            {
                "type": "function",
                "function": {"name": "schedule_reminder", "parameters": {}},
            }
        ]
        orchestrator = Orchestrator(store=TaskStateStore())
        with patch(
            "agent.policies.react.model_step", lambda m, t=None, **k: replies.pop(0)
        ):
            outcome = orchestrator.run_turn(
                task_id="r2",
                text="建提醒",
                tools=tools,
                handlers={"schedule_reminder": lambda title="": "UNKNOWN: 超时"},
                max_rounds=4,
            )
        records = trace_store.read_trace(outcome.trace_id)["records"]
        recovery = [r for r in records if r["type"] == "recovery.selected"]
        self.assertTrue(recovery)
        self.assertEqual(recovery[0]["action"], "stop")
        self.assertTrue(recovery[0]["irreversible"])


if __name__ == "__main__":
    unittest.main()
