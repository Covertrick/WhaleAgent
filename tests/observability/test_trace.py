"""Trace 落盘：三条入口都要能看到逐步过程。不调用真实模型。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.engine.events import StepDecision, ToolCall
from agent.engine.runner import StepPolicy, run_engine
from agent.observability import trace_store


class _FakePolicy(StepPolicy):
    policy_name = "fake"
    policy_version = "9"
    active_request = "整理资料"

    def __init__(self) -> None:
        self.pool_handlers = {"echo": lambda text: "echo:" + text}
        self.messages = [{"role": "user", "content": "整理资料"}]
        self._step = 0

    def next_step(self) -> StepDecision:
        self._step += 1
        if self._step == 1:
            return StepDecision(
                "CONTINUE",
                (ToolCall("echo", {"text": "hi"}, "c1"),),
                ("REACT_BASELINE",),
            )
        return StepDecision("STOP", answer="done", reason_codes=("GOAL_MET",))

    def on_result(self, call: ToolCall, content: str) -> None:
        self.messages.append({"role": "tool", "content": content})


class _Executor:
    def bind_call(self, tool_call_id: str, handlers: dict | None = None) -> None:
        self.handlers = handlers or {}

    def execute(self, name: str, arguments: dict) -> dict:
        handler = (self.handlers or {}).get(name)
        return {"content": handler(**arguments) if handler else "no-handler"}


class TraceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_runtime = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)

    def tearDown(self) -> None:
        trace_store._current.set(None)
        cfg.QQ_RUNTIME = self._old_runtime
        self._tmp.cleanup()

    def _records(self, trace_id: str) -> list[dict]:
        data = trace_store.read_trace(trace_id)
        self.assertIsNotNone(data)
        return list(data["records"])

    def test_engine_records_steps_tools_and_finish(self) -> None:
        result = run_engine(_FakePolicy(), _Executor(), max_rounds=4, channel="test")
        self.assertEqual(result.termination, "GOAL_MET")

        traces = trace_store.list_traces()
        self.assertEqual(len(traces), 1)
        summary = traces[0]
        self.assertTrue(summary["trace_id"].startswith("trace_"))
        self.assertEqual(summary["status"], "succeeded")
        self.assertEqual(summary["policy"], "fake@9")
        self.assertEqual(summary["rounds"], 2)
        self.assertEqual(summary["tool_calls"], 1)

        types = [r["type"] for r in self._records(summary["trace_id"])]
        self.assertEqual(types[0], "run.start")
        self.assertEqual(types[-1], "run.finish")
        self.assertIn("tool.start", types)
        self.assertIn("tool.end", types)
        self.assertEqual(types.count("step.start"), 2)

    def test_tool_end_carries_result_and_outcome(self) -> None:
        run_engine(_FakePolicy(), _Executor(), max_rounds=4, channel="test")
        trace_id = trace_store.list_traces()[0]["trace_id"]
        end = next(r for r in self._records(trace_id) if r["type"] == "tool.end")
        self.assertEqual(end["tool"], "echo")
        self.assertEqual(end["outcome"], "succeeded")
        self.assertEqual(end["result_preview"], "echo:hi")
        self.assertIn("latency_ms", end)

    def test_react_decisions_are_persisted(self) -> None:
        from agent.core.loop import agent_loop

        replies = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "echo", "arguments": "{\"text\": \"hi\"}"},
                    }
                ],
            },
            {"role": "assistant", "content": "done"},
        ]

        def fake_step(messages, tools=None, **kwargs):
            _ = messages, tools, kwargs
            return replies.pop(0)

        with patch("agent.policies.react.model_step", fake_step):
            text = agent_loop(
                [{"role": "user", "content": "ping"}],
                active_request="ping",
                tools=[
                    {
                        "type": "function",
                        "function": {"name": "echo", "parameters": {}},
                    }
                ],
                handlers={"echo": lambda text: "ok"},
                system_provider=lambda _m: "test",
                use_mcp=False,
                extract_memory=False,
                todo_reminder=False,
                max_rounds=4,
                trace_channel="test",
            )

        self.assertEqual(text, "done")
        traces = trace_store.list_traces()
        self.assertEqual(len(traces), 1)
        records = self._records(traces[0]["trace_id"])
        decisions = [r for r in records if r["type"] == "decision"]
        self.assertEqual([d["kind"] for d in decisions], ["CONTINUE", "STOP"])
        self.assertEqual(decisions[0]["reason_codes"], ["REACT_BASELINE"])
        self.assertEqual(records[-1]["status"], "succeeded")

    def test_egaa_plan_snapshot_is_recorded(self) -> None:
        from agent.algorithms.types import PlanNode
        from agent.policies.egaa import EGAAPolicy

        nodes = [
            PlanNode(id="n1", action="note.draft", args={}),
        ]
        policy = EGAAPolicy(nodes, read_binding=lambda key: ("read", {}))
        policy.next_step = lambda: StepDecision("STOP", answer="停", reason_codes=("GOAL_MET",))
        run_engine(policy, None, max_rounds=2, channel="test")
        trace_id = trace_store.list_traces()[0]["trace_id"]
        snapshot = next(
            r for r in self._records(trace_id) if r["type"] == "plan.snapshot"
        )
        self.assertEqual(snapshot["nodes"][0]["id"], "n1")
        self.assertEqual(snapshot["nodes"][0]["action"], "note.draft")

    def test_nested_begin_only_emits_one_finish(self) -> None:
        writer = trace_store.start_trace(trace_id="t-nested", text="x", policy="p@1")
        writer.begin()
        writer.begin()  # 嵌套的 engine 复用同一个 writer
        writer.end(status="succeeded", termination="STOP", rounds=1)
        self.assertFalse(writer.finished)
        writer.end(status="succeeded", termination="STOP", rounds=1)
        self.assertTrue(writer.finished)
        types = [r["type"] for r in self._records("t-nested")]
        self.assertEqual(types.count("run.start"), 1)
        self.assertEqual(types.count("run.finish"), 1)

    def test_missing_trace_returns_none(self) -> None:
        self.assertIsNone(trace_store.read_trace("nope"))


if __name__ == "__main__":
    unittest.main()
