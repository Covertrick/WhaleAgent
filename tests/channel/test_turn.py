"""通道无关的一轮 + 网页通道：不调模型、不连 QQ。"""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.channel import web
from agent.channel.session import SESSIONS
from agent.channel.turn import TurnSpec, execute_turn, open_turn
from agent.harness.runtime import current_run, get_runtime
from agent.observability import trace_store


def _spec(text: str = "hi") -> TurnSpec:
    return TurnSpec(
        channel="test",
        user_id="u1",
        text=text,
        history=[],
        tools=[
            {
                "type": "function",
                "function": {"name": "echo", "parameters": {}},
            }
        ],
        handlers={"echo": lambda text="": f"echo:{text}"},
        system="test system",
        require_contract=False,
    )


class TurnTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_runtime = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)

    def tearDown(self) -> None:
        trace_store._current.set(None)
        cfg.QQ_RUNTIME = self._old_runtime
        self._tmp.cleanup()

    def test_open_then_execute_records_run_and_trace(self) -> None:
        spec = _spec()
        run = open_turn(spec)
        self.assertEqual(run.channel, "test")
        self.assertEqual(run.status, "planning")

        with patch(
            "agent.policies.react.model_step",
            lambda messages, tools=None, **kw: {"role": "assistant", "content": "done"},
        ):
            reply = execute_turn(run, spec)

        self.assertEqual(reply, "done")
        stored = get_runtime().store.load(run.run_id)
        self.assertEqual(stored.status, "succeeded")
        self.assertEqual(stored.policy_name, "react")
        self.assertEqual(stored.reply, "done")

        data = trace_store.read_trace(run.run_id)
        self.assertIsNotNone(data)
        self.assertEqual(data["summary"]["status"], "succeeded")
        finish = [r for r in data["records"] if r["type"] == "run.finish"][-1]
        self.assertEqual(finish["reply"], "done")

    def test_activate_binds_run_in_another_thread(self) -> None:
        from agent.harness.runtime import _current

        run = get_runtime().start_run(
            channel="test", user_id="u1", group_id=None, text="x"
        )
        # start_run 只绑定调用线程；主线程这里先清掉，验证 activate 的作用域
        _current.set(None)
        seen: list[str] = []

        def worker() -> None:
            with get_runtime().activate(run):
                current = current_run()
                seen.append(current.run_id if current else "")

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertEqual(seen, [run.run_id])
        self.assertIsNone(current_run())


class WebChannelTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_runtime = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)
        SESSIONS.clear(web.session_key("t1"))

    def tearDown(self) -> None:
        trace_store._current.set(None)
        SESSIONS.clear(web.session_key("t1"))
        cfg.QQ_RUNTIME = self._old_runtime
        self._tmp.cleanup()

    def _wait_idle(self, session_id: str, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while web.is_busy(session_id) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(web.is_busy(session_id), "后台线程没有结束")

    def test_start_turn_runs_in_background_and_records_history(self) -> None:
        with patch.object(web, "build_web_spec", lambda sid, text, **kw: _spec(text)), patch(
            "agent.policies.react.model_step",
            lambda messages, tools=None, **kw: {
                "role": "assistant",
                "content": "网页回复",
            },
        ):
            run_id = web.start_turn("t1", "你好")
            self.assertTrue(run_id.startswith("run_"))
            self._wait_idle("t1")

        messages = web.history("t1")
        self.assertEqual([m["role"] for m in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["content"], "你好")
        self.assertEqual(messages[1]["content"], "网页回复")

        data = trace_store.read_trace(run_id)
        self.assertIsNotNone(data)
        self.assertEqual(data["summary"]["channel"], "test")

    def test_busy_session_rejects_second_turn(self) -> None:
        gate = threading.Event()

        def slow_execute(run, spec):
            gate.wait(3)
            get_runtime().finish(run, status="succeeded", reply="ok")
            return "ok"

        with patch.object(web, "build_web_spec", lambda sid, text, **kw: _spec(text)), patch.object(
            web, "execute_turn", slow_execute
        ):
            web.start_turn("t1", "第一条")
            with self.assertRaises(web.TurnBusyError):
                web.start_turn("t1", "第二条")
            gate.set()
            self._wait_idle("t1")

    def test_reset_clears_history(self) -> None:
        SESSIONS.append(web.session_key("t1"), "user", "x")
        self.assertEqual(len(web.history("t1")), 1)
        web.reset("t1")
        self.assertEqual(web.history("t1"), [])


if __name__ == "__main__":
    unittest.main()
