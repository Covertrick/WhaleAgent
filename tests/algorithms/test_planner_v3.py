"""最小 Planner：编译、证据图、组合与校验。"""

from __future__ import annotations

import unittest

from agent.algorithms.planner_v3 import TaskSpec, compile_task, prepare
from agent.algorithms.types import BeliefState, Evidence


def _belief(**facts: str) -> BeliefState:
    belief = BeliefState()
    for index, (key, value) in enumerate(facts.items()):
        evidence = Evidence(
            id=f"e{index}",
            fact_key=key,
            value=value,
            source_id="src",
            source_version="1",
            observed_at=0,
            status="VALID",
        )
        belief.evidence[evidence.id] = evidence
        belief.slots[key] = evidence.id
    return belief


class CompileTests(unittest.TestCase):
    def test_single_fact_plan(self) -> None:
        nodes = compile_task(TaskSpec(reads=("database",), write_target="out", value_facts=("database",)))
        self.assertEqual([n.id for n in nodes], ["read_0", "write"])
        self.assertEqual(nodes[1].depends_on_nodes, ["read_0"])

    def test_multi_fact_write_uses_value_from_list(self) -> None:
        nodes = compile_task(
            TaskSpec(
                reads=("start", "end"),
                write_target="window",
                value_facts=("start", "end"),
                template="{start}..{end}",
            )
        )
        write = next(n for n in nodes if n.id == "write")
        self.assertEqual(write.args["value_from"]["facts"], ["start", "end"])

    def test_invalid_plan_rejected(self) -> None:
        from agent.algorithms.types import PlanNode

        broken = [
            PlanNode(id="a", action="x", depends_on_nodes=["missing"]),
            PlanNode(id="b", action="y", depends_on_nodes=["a"]),
        ]
        from agent.algorithms.planner import plan_errors

        self.assertFalse(plan_errors(broken).valid)


class PrepareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.nodes = compile_task(
            TaskSpec(
                reads=("start", "end"),
                write_target="window",
                value_facts=("start", "end"),
                template="{start}..{end}",
            )
        )

    def test_composes_multi_evidence(self) -> None:
        result = prepare(self.nodes, _belief(start="09", end="17"))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["value"], "09..17")
        self.assertEqual(result["sources"], ("start", "end"))

    def test_missing_evidence_rejected(self) -> None:
        result = prepare(self.nodes, _belief(start="09"))
        self.assertFalse(result["ok"])

    def test_graph_exposes_facts(self) -> None:
        result = prepare(self.nodes, _belief(start="09", end="17"))
        graph = result["graph"]
        self.assertEqual(graph["by_node"]["write"], ["start", "end"])
        self.assertEqual(graph["by_fact"]["start"], ["read_0", "write"])


if __name__ == "__main__":
    unittest.main()
