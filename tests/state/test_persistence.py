"""R2：状态持久化与查询层。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import agent.config as cfg
from agent.observability import trace_store
from agent.state import query
from agent.state.protocol import ConstraintSlot, FactSlot
from agent.state.store import TaskStateStore


def _fact(value: str, turn: int = 1) -> tuple[FactSlot, ...]:
    return (FactSlot("database", value, provenance=f"turn:{turn}"),)


class PersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name) / "obs"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_history_survives_restart(self) -> None:
        first = TaskStateStore(persist_dir=self.dir)
        state = first.create("t1", "整理方案", facts=_fact("SQLite"))
        state = first.commit(
            state.derive(updated_by="state_engine", reason="fact_changed", facts=_fact("PostgreSQL", 2)),
            expected_version=1,
        )
        self.assertEqual(state.version, 2)

        second = TaskStateStore(persist_dir=self.dir)
        self.assertTrue(second.exists("t1"))
        self.assertEqual(second.load("t1").version, 2)
        self.assertEqual(
            [s.version for s in second.history("t1")], [1, 2]
        )
        self.assertEqual(
            second.at_version("t1", 1).active_facts()["database@default"], "SQLite"
        )

    def test_state_files_written(self) -> None:
        store = TaskStateStore(persist_dir=self.dir)
        store.create("t1", "g", facts=_fact("SQLite"))
        path = self.dir / "state" / "t1.jsonl"
        self.assertTrue(path.is_file())
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["version"], 1)

    def test_events_persisted_and_reloaded(self) -> None:
        first = TaskStateStore(persist_dir=self.dir)
        first.create("t1", "g")
        first.store = None  # 明确不影响
        second = TaskStateStore(persist_dir=self.dir)
        events = second.events(run_id="t1")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].type, "state.updated")

    def test_conflict_does_not_corrupt_disk(self) -> None:
        store = TaskStateStore(persist_dir=self.dir)
        state = store.create("t1", "g", facts=_fact("SQLite"))
        store.commit(state.derive(updated_by="m", reason="x", facts=_fact("PG", 2)), expected_version=1)
        with self.assertRaises(Exception):
            store.commit(state.derive(updated_by="m", reason="stale"), expected_version=1)
        reloaded = TaskStateStore(persist_dir=self.dir)
        self.assertEqual(reloaded.load("t1").version, 2)

    def test_list_tasks_reads_disk(self) -> None:
        first = TaskStateStore(persist_dir=self.dir)
        first.create("t1", "a")
        first.create("t2", "b")
        second = TaskStateStore(persist_dir=self.dir)
        self.assertEqual(second.list_tasks(), ["t1", "t2"])


class DiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = TaskStateStore()
        self.state = self.store.create(
            "t1",
            "g",
            facts=_fact("SQLite"),
            constraints=(ConstraintSlot("database", "MySQL", -1),),
        )
        self.v2 = self.store.commit(
            self.state.derive(
                updated_by="state_engine",
                reason="scope_refinement",
                facts=(
                    FactSlot("database", "PostgreSQL", scope="production"),
                    FactSlot("database", "SQLite", scope="test"),
                ),
            ),
            expected_version=1,
        )

    def test_change_and_add(self) -> None:
        diff = query.diff_states(self.state, self.v2)
        ops = {(c["field"], c["operation"]) for c in diff["changes"]}
        self.assertIn(("database@default", "REMOVE"), ops)
        self.assertIn(("database@production", "ADD"), ops)
        self.assertIn(("database@test", "ADD"), ops)

    def test_diff_keeps_reason_and_actor(self) -> None:
        diff = query.diff_states(self.state, self.v2)
        self.assertTrue(all(c["updated_by"] == "state_engine" for c in diff["changes"]))
        self.assertEqual(diff["to_version"], 2)

    def test_diff_with_missing_version(self) -> None:
        diff = query.diff_states(None, self.v2)
        self.assertFalse(diff["recorded"])

    def test_snapshot_and_history_shapes(self) -> None:
        snap = query.state_snapshot("t1", self.store)
        self.assertEqual(snap["version"], 2)
        self.assertTrue(any(f["slot_id"] == "database@production" for f in snap["facts"]))
        history = query.state_history("t1", self.store)
        self.assertEqual([h["version"] for h in history], [1, 2])


class IntentViewTests(unittest.TestCase):
    def test_intent_fields_and_honest_gaps(self) -> None:
        intent = SimpleNamespace(
            to_dict=lambda: {
                "intent_id": "int_1",
                "run_id": "run_1",
                "skill": "create_reminder",
                "version": "1.0.0",
                "status": "unknown",
                "effect_class": "irreversible",
                "recovery": "ask_user",
                "args_hash": "abc",
                "idempotency_key": "k",
                "started_at": "t0",
                "finished_at": "t1",
                "result_digest": "x",
                "error": "",
                "usage": {},
            }
        )
        rows = query.map_intents(SimpleNamespace(intents=[intent]))
        self.assertEqual(rows[0]["operation_id"], "int_1")
        self.assertEqual(rows[0]["status"], "unknown")
        self.assertFalse(rows[0]["receipt_recorded"])
        self.assertIsNone(rows[0]["receipt"])


class PlanViewTests(unittest.TestCase):
    def test_nodes_and_timeline(self) -> None:
        records = [
            {"type": "plan.snapshot", "nodes": [{"id": "n1", "action": "note.draft"}]},
            {"type": "plan.created", "plan_id": "p1", "task_state_version": 2},
            {"type": "plan.invalidated", "plan_id": "p1", "reason": "fact_changed:x"},
        ]
        view = query.plans_from_records(records)
        self.assertEqual(view["nodes"][0]["id"], "n1")
        self.assertFalse(view["nodes"][0]["status_recorded"])
        self.assertEqual(len(view["timeline"]), 2)

    def test_depends_on_alias_from_nodes(self) -> None:
        records = [
            {
                "type": "plan.snapshot",
                "nodes": [
                    {"id": "read_0", "action": "read_fact"},
                    {
                        "id": "write",
                        "action": "write_fact",
                        "depends_on_nodes": ["read_0"],
                    },
                ],
            }
        ]
        view = query.plans_from_records(records)
        write = next(n for n in view["nodes"] if n["id"] == "write")
        self.assertEqual(write["depends_on"], ["read_0"])

    def test_no_plan_events(self) -> None:
        view = query.plans_from_records([])
        self.assertEqual(view["nodes"], [])
        self.assertIn("没有计划事件", view["note"])


class EventMergeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)

    def tearDown(self) -> None:
        from agent.harness.runtime import _current

        _current.set(None)
        trace_store._current.set(None)
        cfg.QQ_RUNTIME = self._old
        self._tmp.cleanup()

    def test_merge_trace_and_state_events(self) -> None:
        from agent.harness.runtime import get_runtime

        run = get_runtime().start_run(
            channel="qq", user_id="u1", group_id=None, text="hi"
        )
        store = TaskStateStore(persist_dir=Path(self._tmp.name) / "obs")
        store.create(f"task:{run.session_key}", "g", facts=_fact("SQLite"))
        writer = trace_store.start_trace(trace_id=run.run_id, channel="qq", text="hi")
        writer.begin()
        trace_store.emit("tool.start", tool="read_note")
        writer.end(status="succeeded", termination="STOP", reply="ok", rounds=1)
        trace_store.release_if_finished(writer)

        rows = query.run_events(run.run_id, store)
        sources = {row["source"] for row in rows}
        self.assertEqual(sources, {"trace", "state"})
        self.assertTrue(any(row["type"] == "state.updated" for row in rows))

        timeline = query.run_timeline(run.run_id, store)
        self.assertEqual(timeline["run_id"], run.run_id)
        self.assertEqual(len(timeline["events"]), len(rows))
        self.assertTrue(all("seq" in row for row in timeline["events"]))

    def test_bundle_without_state_is_marked(self) -> None:
        from agent.harness.runtime import get_runtime

        run = get_runtime().start_run(
            channel="qq", user_id="u2", group_id=None, text="hi"
        )
        bundle = query.run_bundle(run.run_id, state_store=TaskStateStore())
        self.assertFalse(bundle["state_recorded"])
        self.assertIsNone(bundle["state_version"])


if __name__ == "__main__":
    unittest.main()
