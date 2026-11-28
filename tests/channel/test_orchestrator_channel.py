"""S6：通道切到 Orchestrator，且 QQ_ORCHESTRATOR=0 时行为完全不变。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.channel.turn import TurnSpec, execute_turn
from agent.harness.effect import RunStatus
from agent.harness.runtime import get_runtime
from agent.observability import trace_store
from agent.orchestrator import get_store, reset_store

TOOLS = [{"type": "function", "function": {"name": "echo", "parameters": {}}}]
HANDLERS = {"echo": lambda text="": "ok"}


def _spec(text: str) -> TurnSpec:
    return TurnSpec(
        channel="qq",
        user_id="u1",
        group_id=None,
        text=text,
        history=[],
        tools=TOOLS,
        handlers=HANDLERS,
        system="SYS",
        require_contract=False,
    )


class ChannelOrchestratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)
        reset_store()
        self.runtime = get_runtime()

    def tearDown(self) -> None:
        from agent.harness.runtime import _current

        _current.set(None)
        trace_store._current.set(None)
        reset_store()
        cfg.QQ_RUNTIME = self._old
        self._tmp.cleanup()

    def _run(self, text: str, *, orchestrator: bool) -> tuple[str, object]:
        run = self.runtime.start_run(
            channel="qq", user_id="u1", group_id=None, text=text, require_contract=False
        )
        env = {"QQ_ORCHESTRATOR": "1" if orchestrator else "0"}
        with patch.dict(os.environ, env), patch(
            "agent.policies.react.model_step",
            lambda m, t=None, **k: {"role": "assistant", "content": "回答"},
        ):
            reply = execute_turn(run, _spec(text))
        return reply, self.runtime.store.load(run.run_id)

    def test_flag_off_uses_legacy_path(self) -> None:
        reply, stored = self._run("你好", orchestrator=False)
        self.assertEqual(reply, "回答")
        self.assertEqual(stored.status, RunStatus.SUCCEEDED.value)
        data = trace_store.read_trace(stored.run_id)
        types = [r["type"] for r in data["records"]] if data else []
        self.assertNotIn("stage.start", types)

    def test_flag_on_runs_orchestrator_and_keeps_ledger(self) -> None:
        reply, stored = self._run("你好", orchestrator=True)
        self.assertEqual(reply, "回答")
        self.assertEqual(stored.status, RunStatus.SUCCEEDED.value)
        self.assertEqual(stored.reply, "回答")
        data = trace_store.read_trace(stored.run_id)
        types = [r["type"] for r in data["records"]]
        self.assertIn("stage.start", types)
        self.assertIn("run.finish", types)

    def test_parity_between_paths(self) -> None:
        legacy, _ = self._run("同一句", orchestrator=False)
        orchestrated, _ = self._run("同一句", orchestrator=True)
        self.assertEqual(legacy, orchestrated)

    def test_task_state_persists_across_turns(self) -> None:
        env = {"QQ_ORCHESTRATOR": "1"}
        with patch.dict(os.environ, env):
            for text in ("数据库用 SQLite。", "数据库改成 PostgreSQL。"):
                run = self.runtime.start_run(
                    channel="qq",
                    user_id="u1",
                    group_id=None,
                    text=text,
                    require_contract=False,
                )
                with patch(
                    "agent.policies.react.model_step",
                    lambda m, t=None, **k: {"role": "assistant", "content": "ok"},
                ):
                    execute_turn(run, _spec(text))
        state = get_store().load(f"task:{run.session_key}")
        self.assertEqual(state.active_facts()["database@default"], "PostgreSQL")
        self.assertTrue(state.superseded)

    def test_unsuccessful_outcome_marks_run_failed(self) -> None:
        run = self.runtime.start_run(
            channel="qq", user_id="u1", group_id=None, text="x", require_contract=False
        )
        with patch.dict(os.environ, {"QQ_ORCHESTRATOR": "1"}), patch(
            "agent.policies.react.model_step",
            lambda m, t=None, **k: {"role": "assistant", "content": ""},
        ):
            execute_turn(run, _spec("x"))
        self.assertEqual(self.runtime.store.load(run.run_id).status, RunStatus.FAILED.value)

    def test_project_sync_stays_on_legacy_path(self) -> None:
        """EGAA 计划流程还没移植，Orchestrator 开启时也不能接管。"""
        from types import SimpleNamespace

        spec = _spec("整理项目资料")
        spec.project_sync = True
        run = self.runtime.start_run(
            channel="qq", user_id="u1", group_id=None, text=spec.text, require_contract=False
        )
        with patch.dict(os.environ, {"QQ_ORCHESTRATOR": "1"}), patch(
            "agent.channel.turn.run_project_sync",
            lambda *a, **k: SimpleNamespace(reply="sync-reply"),
        ):
            reply = execute_turn(run, spec)
        self.assertEqual(reply, "sync-reply")
        data = trace_store.read_trace(run.run_id)
        types = [r["type"] for r in data["records"]] if data else []
        self.assertNotIn("stage.start", types)


if __name__ == "__main__":
    unittest.main()
