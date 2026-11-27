"""协议层：版本、CAS、计划失效、执行结果语义。"""

from __future__ import annotations

import unittest

from agent.state import (
    ConstraintSlot,
    ExecutionPlan,
    ExecutionResult,
    FactSlot,
    StateConflict,
    TaskStateStore,
)


def _store_with_fact() -> tuple[TaskStateStore, object]:
    store = TaskStateStore()
    state = store.create(
        "t1",
        "整理方案",
        facts=(FactSlot("database", "SQLite", provenance="turn:1"),),
        constraints=(ConstraintSlot("database", "MySQL", -1),),
    )
    return store, state


class VersionTests(unittest.TestCase):
    def test_create_is_v1(self) -> None:
        store, state = _store_with_fact()
        self.assertEqual(state.version, 1)
        self.assertEqual(state.parent_version, 0)
        self.assertEqual(store.load("t1").version, 1)

    def test_derive_increments(self) -> None:
        store, state = _store_with_fact()
        new = state.derive(
            updated_by="state_engine",
            reason="fact_changed:database",
            facts=(FactSlot("database", "PostgreSQL", provenance="turn:2"),),
        )
        self.assertEqual(new.version, 2)
        self.assertEqual(new.parent_version, 1)
        self.assertEqual(store.commit(new, expected_version=1).version, 2)

    def test_derive_requires_provenance_of_change(self) -> None:
        _, state = _store_with_fact()
        with self.assertRaises(ValueError):
            state.derive(updated_by="", reason="x")
        with self.assertRaises(ValueError):
            state.derive(updated_by="state_engine", reason="")

    def test_old_snapshot_is_immutable(self) -> None:
        store, state = _store_with_fact()
        new = state.derive(
            updated_by="state_engine",
            reason="fact_changed",
            facts=(FactSlot("database", "PostgreSQL"),),
        )
        store.commit(new, expected_version=1)
        old = store.at_version("t1", 1)
        self.assertIsNotNone(old)
        self.assertEqual(old.active_facts()["database@default"], "SQLite")
        self.assertEqual(store.load("t1").active_facts()["database@default"], "PostgreSQL")


class CommitTests(unittest.TestCase):
    def test_commit_wrong_expected_version_conflicts(self) -> None:
        store, state = _store_with_fact()
        new = state.derive(updated_by="state_engine", reason="x")
        store.commit(new, expected_version=1)
        stale = new.derive(updated_by="state_engine", reason="y")
        with self.assertRaises(StateConflict) as ctx:
            store.commit(stale, expected_version=1)
        self.assertEqual(ctx.exception.current, 2)
        self.assertEqual(store.load("t1").version, 2)

    def test_conflict_writes_nothing(self) -> None:
        store, state = _store_with_fact()
        new = state.derive(updated_by="state_engine", reason="x")
        store.commit(new, expected_version=1)
        before = store.load("t1")
        with self.assertRaises(StateConflict):
            store.commit(new.derive(updated_by="m", reason="z"), expected_version=1)
        self.assertEqual(store.load("t1").version, before.version)
        self.assertEqual(store.load("t1").reason, before.reason)

    def test_version_jump_rejected(self) -> None:
        store, state = _store_with_fact()
        skipped = state.derive(updated_by="m", reason="x").derive(updated_by="m", reason="y")
        with self.assertRaises(ValueError):
            store.commit(skipped, expected_version=1)

    def test_conflict_emits_event(self) -> None:
        store, state = _store_with_fact()
        store.commit(state.derive(updated_by="m", reason="x"), expected_version=1)
        with self.assertRaises(StateConflict):
            store.commit(state.derive(updated_by="m", reason="y"), expected_version=1)
        types = [event.type for event in store.events()]
        self.assertIn("state.conflict", types)


class PlanTests(unittest.TestCase):
    def test_plan_valid_when_dependencies_unchanged(self) -> None:
        store, state = _store_with_fact()
        plan = ExecutionPlan(
            "p1",
            task_state_version=1,
            dependencies=("database@default",),
        )
        store.commit(
            state.derive(updated_by="planner", reason="unrelated", goal="新目标"),
            expected_version=1,
        )
        self.assertTrue(store.validate_plan(plan, "t1").active)

    def test_plan_invalidated_on_fact_change(self) -> None:
        store, state = _store_with_fact()
        plan = ExecutionPlan(
            "p1",
            task_state_version=1,
            dependencies=("database@default",),
        )
        store.commit(
            state.derive(
                updated_by="state_engine",
                reason="fact_changed",
                facts=(FactSlot("database", "PostgreSQL"),),
            ),
            expected_version=1,
        )
        result = store.validate_plan(plan, "t1")
        self.assertEqual(result.status, "invalidated")
        self.assertIn("fact_changed:database@default", result.invalidated_by)

    def test_plan_invalidated_on_constraint_change(self) -> None:
        store, state = _store_with_fact()
        plan = ExecutionPlan(
            "p1",
            task_state_version=1,
            dependencies=("database@production",),
        )
        store.commit(
            state.derive(
                updated_by="state_engine",
                reason="constraint_added",
                constraints=(
                    ConstraintSlot("database", "MySQL", -1),
                    ConstraintSlot("database", "Oracle", -1),
                ),
            ),
            expected_version=1,
        )
        self.assertEqual(store.validate_plan(plan, "t1").status, "invalidated")

    def test_plan_with_unknown_version_invalidated(self) -> None:
        store, _ = _store_with_fact()
        plan = ExecutionPlan("p1", task_state_version=99, dependencies=("database@default",))
        self.assertIn("unknown_version", store.validate_plan(plan, "t1").invalidated_by)

    def test_completed_plan_not_revalidated(self) -> None:
        store, state = _store_with_fact()
        plan = ExecutionPlan(
            "p1", task_state_version=1, dependencies=("database@default",), status="completed"
        )
        store.commit(state.derive(updated_by="m", reason="x"), expected_version=1)
        self.assertEqual(store.validate_plan(plan, "t1").status, "completed")


class ResultTests(unittest.TestCase):
    def test_unknown_is_never_success(self) -> None:
        result = ExecutionResult("i1", "create_reminder", "unknown", verified=False)
        self.assertFalse(result.is_success)

    def test_unverified_success_is_not_success(self) -> None:
        self.assertFalse(ExecutionResult("i1", "t", "succeeded", verified=False).is_success)

    def test_verified_success(self) -> None:
        self.assertTrue(ExecutionResult("i1", "t", "succeeded", verified=True).is_success)

    def test_illegal_status_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ExecutionResult("i1", "t", "maybe")


class EventTests(unittest.TestCase):
    def test_events_monotonic_with_version(self) -> None:
        store, state = _store_with_fact()
        store.commit(state.derive(updated_by="m", reason="x"), expected_version=1)
        events = store.events()
        self.assertEqual([event.seq for event in events], sorted(event.seq for event in events))
        self.assertEqual(events[-1].state_version, 2)
        self.assertEqual(events[-1].type, "state.updated")


if __name__ == "__main__":
    unittest.main()
