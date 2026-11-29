"""EGAA v3 原型：多证据组合、证据图、动作校验、有界回退。"""

from __future__ import annotations

import unittest

from agent.algorithms.types import BeliefState, Evidence, PlanNode
from agent.algorithms.v3 import (
    compose_value,
    evidence_graph,
    should_fallback,
    verify_action,
)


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


class ComposeTests(unittest.TestCase):
    def test_single_fact(self) -> None:
        node = PlanNode(id="n1", action="write", args={"value_from": {"fact_key": "a"}})
        result = compose_value(node, _belief(a="1"))
        self.assertEqual(result.value, "1")
        self.assertEqual(result.sources, ("a",))

    def test_multi_fact_joiner(self) -> None:
        node = PlanNode(
            id="n1",
            action="write",
            args={"value_from": {"facts": ["a", "b"], "joiner": " -> "}},
        )
        result = compose_value(node, _belief(a="1", b="2"))
        self.assertEqual(result.value, "1 -> 2")
        self.assertEqual(result.sources, ("a", "b"))

    def test_template(self) -> None:
        node = PlanNode(
            id="n1",
            action="write",
            args={
                "value_from": {
                    "facts": ["start", "end"],
                    "template": "{start}..{end}",
                }
            },
        )
        result = compose_value(node, _belief(start="9", end="17"))
        self.assertEqual(result.value, "9..17")

    def test_missing_fact_raises(self) -> None:
        from agent.algorithms.planner import ResolveError

        node = PlanNode(id="n1", action="write", args={"value_from": {"facts": ["a", "b"]}})
        with self.assertRaises(ResolveError):
            compose_value(node, _belief(a="1"))


class GraphTests(unittest.TestCase):
    def test_graph_maps_both_directions(self) -> None:
        nodes = [
            PlanNode(id="n1", action="read", requires_evidence=["a"]),
            PlanNode(id="n2", action="write", args={"value_from": {"facts": ["a", "b"]}}),
            PlanNode(id="n3", action="notify"),
        ]
        graph = evidence_graph(nodes)
        self.assertEqual(graph["by_fact"]["a"], ["n1", "n2"])
        self.assertEqual(graph["by_node"]["n2"], ["a", "b"])
        self.assertEqual(graph["orphans"], ["n3"])


class VerifyTests(unittest.TestCase):
    def test_valid_composition(self) -> None:
        node = PlanNode(id="n1", action="write", args={"value_from": {"fact_key": "a"}})
        ok, reason = verify_action(node, {"value": "1"}, _belief(a="1"))
        self.assertTrue(ok, reason)

    def test_mismatch_detected(self) -> None:
        node = PlanNode(id="n1", action="write", args={"value_from": {"fact_key": "a"}})
        ok, reason = verify_action(node, {"value": "stale"}, _belief(a="1"))
        self.assertFalse(ok)
        self.assertEqual(reason, "value_mismatch_with_evidence")

    def test_missing_evidence(self) -> None:
        node = PlanNode(
            id="n1", action="write", args={"value_from": {"facts": ["a", "b"]}}
        )
        ok, _ = verify_action(node, {}, _belief(a="1"))
        self.assertFalse(ok)

    def test_no_binding_is_fine(self) -> None:
        node = PlanNode(id="n1", action="notify")
        ok, reason = verify_action(node, {}, BeliefState())
        self.assertTrue(ok)
        self.assertEqual(reason, "no_evidence_binding")


class FallbackTests(unittest.TestCase):
    def test_bounded(self) -> None:
        self.assertFalse(should_fallback(0)[0])
        self.assertTrue(should_fallback(2)[0])
        self.assertTrue(should_fallback(0, last_error="plan_not_expressive")[0])


if __name__ == "__main__":
    unittest.main()
