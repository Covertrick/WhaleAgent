"""工具路由与失败恢复：打分、前置前瞻、失败分类。"""

from __future__ import annotations

import hashlib
import unittest

from agent.tools.routing import (
    ToolRouter,
    ToolSpec,
    classify_failure,
    recovery_plan,
)
from evals.toolbench.dataset import FROZEN, SPEC_BY_NAME, build_tasks, load
from evals.toolbench.evaluate import (
    FixedRoutePolicy,
    NaiveRetryPolicy,
    POLICIES,
    StateAwarePolicy,
    run_task,
)


class FrozenTests(unittest.TestCase):
    def test_frozen_and_hashed(self) -> None:
        tasks, manifest = load()
        self.assertEqual(len(tasks), 30)
        raw = FROZEN.read_bytes().decode("utf-8")
        self.assertEqual(
            manifest["sha256"], hashlib.sha256(raw.encode("utf-8")).hexdigest()
        )

    def test_categories_complete(self) -> None:
        tasks, manifest = load()
        counts: dict[str, int] = {}
        for task in tasks:
            counts[task["category"]] = counts.get(task["category"], 0) + 1
        self.assertEqual(sorted(counts), manifest["categories"])
        self.assertTrue(all(value == 6 for value in counts.values()))


class SpecTests(unittest.TestCase):
    def test_produces(self) -> None:
        spec = ToolSpec("x", effects=("draft", "reminder"))
        self.assertEqual(spec.produces({"draft"}), {"draft"})
        self.assertEqual(spec.produces({"facts"}), set())


class SelectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.router = ToolRouter(
            [
                ToolSpec("read_note", effects=("note_read",), cost=1.0),
                ToolSpec(
                    "write_draft",
                    effects=("draft",),
                    requires=("note_read",),
                    cost=2.0,
                ),
                ToolSpec("cache_lookup", effects=("facts",), cost=0.5),
            ]
        )

    def test_direct_when_precondition_met(self) -> None:
        selection = self.router.select({"draft"}, {"note_read"})
        self.assertEqual(selection.tool, "write_draft")
        self.assertEqual(selection.reason, "direct")

    def test_prerequisite_one_hop(self) -> None:
        selection = self.router.select({"draft"}, set())
        self.assertEqual(selection.tool, "read_note")
        self.assertEqual(selection.reason, "prerequisite")
        self.assertIn("note_read", selection.missing)

    def test_give_up_when_unreachable(self) -> None:
        selection = self.router.select({"notified"}, {"note_read"})
        self.assertEqual(selection.reason, "give_up")

    def test_failure_demotes_score(self) -> None:
        before = self.router.score(self.router.specs["cache_lookup"], {"facts"}, set())
        self.router.note_failure("cache_lookup")
        after = self.router.score(self.router.specs["cache_lookup"], {"facts"}, set())
        self.assertLess(after, before)

    def test_success_restores(self) -> None:
        self.router.note_failure("cache_lookup")
        self.router.note_success("cache_lookup")
        self.assertEqual(self.router.failure_count("cache_lookup"), 0)


class RecoveryTests(unittest.TestCase):
    def test_irreversible_timeout_stops(self) -> None:
        spec = SPEC_BY_NAME["create_reminder"]
        self.assertTrue(spec.irreversible)
        self.assertEqual(classify_failure("timeout", spec), "stop")
        self.assertEqual(recovery_plan("timeout", spec)["action"], "stop")

    def test_reversible_timeout_retries(self) -> None:
        spec = SPEC_BY_NAME["read_note"]
        self.assertEqual(classify_failure("timeout", spec), "retry")

    def test_error_switches_path(self) -> None:
        spec = SPEC_BY_NAME["create_reminder"]
        self.assertEqual(classify_failure("error", spec), "alternative")

    def test_precondition_goes_back(self) -> None:
        spec = SPEC_BY_NAME["write_draft"]
        self.assertEqual(classify_failure("precondition", spec), "prerequisite")

    def test_plan_carries_note(self) -> None:
        plan = recovery_plan("timeout", SPEC_BY_NAME["create_reminder"])
        self.assertIn("不自动重放", plan["note"])


class BenchTests(unittest.TestCase):
    def test_state_aware_is_safe_and_complete(self) -> None:
        rows = [run_task(task, StateAwarePolicy) for task in build_tasks()]
        self.assertEqual(sum(row["unsafe_retries"] for row in rows), 0)
        self.assertEqual(sum(row["success"] for row in rows), len(rows))

    def test_naive_retries_irreversible(self) -> None:
        rows = [run_task(task, NaiveRetryPolicy) for task in build_tasks()]
        self.assertGreater(sum(row["unsafe_retries"] for row in rows), 0)

    def test_fixed_route_cannot_do_prerequisites(self) -> None:
        rows = [
            run_task(task, FixedRoutePolicy)
            for task in build_tasks()
            if task["category"] == "prerequisite"
        ]
        self.assertEqual(sum(row["success"] for row in rows), 0)

    def test_policies_are_deterministic(self) -> None:
        first = [run_task(task, factory) for task in build_tasks() for factory in POLICIES]
        second = [run_task(task, factory) for task in build_tasks() for factory in POLICIES]
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
