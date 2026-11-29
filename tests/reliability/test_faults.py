"""S2 可靠性：跨进程 CAS、序号恢复、写失败、封禁持久化、SQLite 并发、崩溃恢复。"""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.db import connect as db_connect
from agent.harness.effect import IntentStatus
from agent.state.protocol import FactSlot
from agent.state.store import StateConflict, TaskStateStore
from agent.tools.blocked import PersistentBlockedSet


def _fact(value: str) -> tuple[FactSlot, ...]:
    return (FactSlot("database", value),)


class CasTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_cross_instance_cas_blocks_second_writer(self) -> None:
        first = TaskStateStore(persist_dir=self.dir)
        state = first.create("t1", "g", facts=_fact("SQLite"))
        a = TaskStateStore(persist_dir=self.dir)
        b = TaskStateStore(persist_dir=self.dir)
        sa, sb = a.load("t1"), b.load("t1")
        a.commit(sa.derive(updated_by="a", reason="a"), expected_version=1)
        with self.assertRaises(StateConflict):
            b.commit(sb.derive(updated_by="b", reason="b"), expected_version=1)
        versions = [s.version for s in TaskStateStore(persist_dir=self.dir).history("t1")]
        self.assertEqual(versions, [1, 2])

    def test_create_twice_is_rejected(self) -> None:
        first = TaskStateStore(persist_dir=self.dir)
        first.create("t1", "g")
        second = TaskStateStore(persist_dir=self.dir)
        with self.assertRaises(ValueError):
            second.create("t1", "g")

    def test_seq_continues_after_restart(self) -> None:
        first = TaskStateStore(persist_dir=self.dir)
        state = first.create("t1", "g")
        first.commit(state.derive(updated_by="m", reason="a"), expected_version=1)
        before = max(e.seq for e in first.events(run_id="t1"))

        second = TaskStateStore(persist_dir=self.dir)
        s2 = second.load("t1")
        second.commit(s2.derive(updated_by="m", reason="b"), expected_version=2)
        after = [e.seq for e in second.events(run_id="t1")]
        self.assertTrue(all(seq > before for seq in after), after)
        self.assertEqual(len(after), len(set(after)))

    def test_disk_failure_does_not_advance_memory(self) -> None:
        store = TaskStateStore(persist_dir=self.dir)
        state = store.create("t1", "g")

        def boom(_state):
            raise OSError("disk full")

        with patch.object(store, "_append_snapshot", boom):
            with self.assertRaises(OSError):
                store.commit(state.derive(updated_by="m", reason="x"), expected_version=1)
        self.assertEqual(store.load("t1").version, 1)


class BlockedPersistTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "blocked.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_set_survives_new_instance(self) -> None:
        first = PersistentBlockedSet(self.path, "task:x")
        first.add("schedule_reminder")
        second = PersistentBlockedSet(self.path, "task:x")
        self.assertIn("schedule_reminder", second)
        second.discard("schedule_reminder")
        self.assertNotIn("schedule_reminder", PersistentBlockedSet(self.path, "task:x"))

    def test_keys_are_isolated(self) -> None:
        PersistentBlockedSet(self.path, "task:a").add("t")
        self.assertNotIn("t", PersistentBlockedSet(self.path, "task:b"))


class SqliteBusyTests(unittest.TestCase):
    def test_second_writer_waits_instead_of_failing(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = Path(tmp) / "busy.db"
            setup = db_connect(db)
            setup.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
            setup.commit()
            setup.close()

            ready = threading.Event()

            def holder() -> None:
                conn = db_connect(db)
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT INTO t (v) VALUES ('a')")
                ready.set()
                time.sleep(0.4)
                conn.commit()
                conn.close()

            thread = threading.Thread(target=holder, daemon=True)
            thread.start()
            self.assertTrue(ready.wait(timeout=5))
            writer = db_connect(db)
            started = time.time()
            writer.execute("INSERT INTO t (v) VALUES ('b')")
            writer.commit()
            elapsed = time.time() - started
            rows = writer.execute("SELECT COUNT(*) FROM t").fetchone()[0]
            writer.close()
            thread.join(timeout=5)
        self.assertEqual(rows, 2)
        self.assertLess(elapsed, 5.0)


class CrashRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)

    def tearDown(self) -> None:
        from agent.harness.runtime import _current

        _current.set(None)
        cfg.QQ_RUNTIME = self._old
        self._tmp.cleanup()

    def test_started_intent_becomes_unknown_and_not_replayed(self) -> None:
        from agent.harness.runtime import get_runtime

        runtime = get_runtime()
        run = runtime.start_run(
            channel="test", user_id="u1", group_id=None, text="hi", require_contract=False
        )
        with runtime.activate(run):
            intent = runtime.begin_intent(run, "schedule_reminder", {"title": "x"})
            self.assertNotIsInstance(intent, str)
        # 模拟进程在 STARTED 之后崩溃：不调用 complete_intent，直接恢复
        runtime.recover_open_runs()
        stored = runtime.store.load(run.run_id)
        statuses = [i.status for i in stored.intents]
        self.assertEqual(statuses, [IntentStatus.UNKNOWN.value])
        self.assertEqual(len(stored.intents), 1)

    def test_receipt_persistence_failure_keeps_started(self) -> None:
        """回执写盘失败：不得伪造成功；重载后仍是 STARTED，恢复为 UNKNOWN。"""
        from agent.harness.runtime import get_runtime

        runtime = get_runtime()
        run = runtime.start_run(
            channel="test", user_id="u2", group_id=None, text="hi", require_contract=False
        )
        with runtime.activate(run):
            intent = runtime.begin_intent(run, "schedule_reminder", {"title": "y"})
            self.assertNotIsInstance(intent, str)
            with patch.object(runtime.store, "save", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    runtime.complete_intent(
                        run, intent, status=IntentStatus.SUCCEEDED, result="ok"
                    )
        reloaded = runtime.store.load(run.run_id)
        self.assertEqual([i.status for i in reloaded.intents], [IntentStatus.STARTED.value])
        runtime.recover_open_runs()
        self.assertEqual(
            [i.status for i in runtime.store.load(run.run_id).intents],
            [IntentStatus.UNKNOWN.value],
        )


if __name__ == "__main__":
    unittest.main()
