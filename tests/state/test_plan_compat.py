"""协议前向兼容：缺字段的旧快照能读，新字段能往返。"""

from __future__ import annotations

import unittest
from dataclasses import asdict

from agent.state.protocol import ExecutionPlan


class PlanCompatibilityTests(unittest.TestCase):
    def test_old_snapshot_without_new_fields(self) -> None:
        payload = {
            "plan_id": "p1",
            "task_state_version": 3,
            "dependencies": ["database@default"],
            "steps": ["respond"],
            "status": "active",
            "invalidated_by": "",
        }
        plan = ExecutionPlan(**payload)
        self.assertEqual(plan.nodes, ())
        self.assertTrue(plan.active)

    def test_roundtrip_keeps_nodes(self) -> None:
        plan = ExecutionPlan(
            plan_id="p2",
            task_state_version=4,
            steps=("respond",),
            nodes=({"id": "write", "action": "write_fact"},),
        )
        restored = ExecutionPlan(**asdict(plan))
        self.assertEqual(restored.nodes, plan.nodes)

    def test_nodes_do_not_affect_status(self) -> None:
        plan = ExecutionPlan(plan_id="p3", task_state_version=1, nodes=({"id": "x"},))
        self.assertTrue(plan.active)


if __name__ == "__main__":
    unittest.main()
