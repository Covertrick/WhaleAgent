"""Orchestrator（S2）：阶段事件、状态版本、与旧路径输出一致。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.core.loop import agent_loop
from agent.memory import session_state
from agent.observability import trace_store
from agent.orchestrator import STAGES, Orchestrator
from agent.state.store import TaskStateStore

TOOLS = [{"type": "function", "function": {"name": "echo", "parameters": {}}}]
HANDLERS = {"echo": lambda text="": "ok"}


def _stop(text: str = "done") -> dict:
    return {"role": "assistant", "content": text}


class OrchestratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_runtime = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)
        session_state.clear_all()

    def tearDown(self) -> None:
        trace_store._current.set(None)
        session_state.clear_all()
        cfg.QQ_RUNTIME = self._old_runtime
        self._tmp.cleanup()

    def _run(self, text: str, *, task_id: str = "t1") -> object:
        orchestrator = Orchestrator(store=TaskStateStore())
        with patch("agent.policies.react.model_step", lambda m, t=None, **k: _stop()):
            return orchestrator.run_turn(
                task_id=task_id,
                text=text,
                tools=TOOLS,
                handlers=HANDLERS,
                max_rounds=3,
            )

    def test_turn_succeeds_and_bumps_state(self) -> None:
        outcome = self._run("数据库用 SQLite。")
        self.assertTrue(outcome.success)
        self.assertEqual(outcome.reply, "done")
        # v1 创建 → v2 事实入库 → v3 本轮完成
        self.assertGreaterEqual(outcome.state_version, 3)
        self.assertTrue(outcome.state_changed)
        self.assertGreater(outcome.context_tokens, 0)

    def test_trace_has_all_stages(self) -> None:
        outcome = self._run("数据库用 SQLite。")
        data = trace_store.read_trace(outcome.trace_id)
        self.assertIsNotNone(data)
        records = data["records"]
        started = [
            r["stage"] for r in records if r.get("type") == "stage.start"
        ]
        self.assertEqual(started, list(STAGES))
        ends = [r for r in records if r.get("type") == "stage.end"]
        self.assertEqual(len(ends), len(STAGES))
        self.assertTrue(all(r.get("ok") for r in ends))
        self.assertEqual(records[0]["type"], "run.start")
        self.assertEqual(records[-1]["type"], "run.finish")

    def test_retrieval_stage_is_explicitly_skipped(self) -> None:
        outcome = self._run("随便说说")
        records = trace_store.read_trace(outcome.trace_id)["records"]
        retrieval_end = next(
            r
            for r in records
            if r.get("type") == "stage.end" and r.get("stage") == "retrieval"
        )
        self.assertEqual(retrieval_end.get("skipped"), "not_wired_until_S3")

    def test_parity_with_legacy_path(self) -> None:
        orchestrator = Orchestrator(store=TaskStateStore())
        with patch(
            "agent.policies.react.model_step", lambda m, t=None, **k: _stop("相同回复")
        ):
            legacy = agent_loop(
                [{"role": "user", "content": "你好"}],
                active_request="你好",
                tools=TOOLS,
                handlers=HANDLERS,
                system_provider=lambda _m: "sys",
                use_mcp=False,
                extract_memory=False,
                todo_reminder=False,
                max_rounds=3,
            )
            outcome = orchestrator.run_turn(
                task_id="tp", text="你好", tools=TOOLS, handlers=HANDLERS
            )
        self.assertEqual(outcome.reply, legacy)
        self.assertEqual(outcome.reply, "相同回复")

    def test_second_turn_supersedes_fact(self) -> None:
        orchestrator = Orchestrator(store=TaskStateStore())
        with patch("agent.policies.react.model_step", lambda m, t=None, **k: _stop()):
            first = orchestrator.run_turn(
                task_id="t2", text="数据库用 SQLite。", tools=TOOLS, handlers=HANDLERS
            )
            second = orchestrator.run_turn(
                task_id="t2", text="数据库改成 PostgreSQL。", tools=TOOLS, handlers=HANDLERS
            )
        self.assertGreater(second.state_version, first.state_version)
        state = orchestrator.store.load("t2")
        self.assertEqual(state.active_facts()["database@default"], "PostgreSQL")
        self.assertTrue(state.superseded)

    def test_history_gets_assistant_reply(self) -> None:
        history: list[dict] = []
        orchestrator = Orchestrator(store=TaskStateStore())
        with patch("agent.policies.react.model_step", lambda m, t=None, **k: _stop("答案")):
            orchestrator.run_turn(
                task_id="t3", text="问题", history=history, tools=TOOLS, handlers=HANDLERS
            )
        self.assertEqual(history[-1], {"role": "assistant", "content": "答案"})

    def test_engine_stage_records_tool_call(self) -> None:
        replies = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "echo", "arguments": '{"text": "hi"}'},
                    }
                ],
            },
            _stop("done"),
        ]
        orchestrator = Orchestrator(store=TaskStateStore())
        with patch("agent.policies.react.model_step", lambda m, t=None, **k: replies.pop(0)):
            outcome = orchestrator.run_turn(
                task_id="t4", text="跑一下", tools=TOOLS, handlers=HANDLERS, max_rounds=4
            )
        types = [r["type"] for r in trace_store.read_trace(outcome.trace_id)["records"]]
        self.assertIn("tool.start", types)
        self.assertIn("tool.end", types)


if __name__ == "__main__":
    unittest.main()
