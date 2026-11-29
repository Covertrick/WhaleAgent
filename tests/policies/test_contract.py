"""S5：策略注册表、Runtime Contract、策略沙箱边界。"""

from __future__ import annotations

import unittest

from agent.engine.runner import StepPolicy
from agent.policies import registry
from agent.policies.contract import (
    PolicyContractError,
    contract_for,
    contract_for_class,
    fingerprint,
)


class FakePolicy(StepPolicy):
    policy_name = "fake"
    policy_version = "1"
    policy_config = {"max_rounds": 3}

    def next_step(self):  # pragma: no cover - 仅用于契约检查
        raise NotImplementedError


class RegistryTests(unittest.TestCase):
    def test_builtin_policies_registered(self) -> None:
        names = {(row["name"], row["version"]) for row in registry.known()}
        self.assertIn(("react", "1"), names)
        self.assertIn(("egaa", "2"), names)

    def test_resolve_exact_and_latest(self) -> None:
        self.assertEqual(registry.resolve("react", "1").version, "1")
        self.assertEqual(registry.resolve("egaa").version, "2")

    def test_unknown_policy_raises(self) -> None:
        with self.assertRaises(registry.PolicyRegistryError):
            registry.resolve("nope", "9")

    def test_empty_name_rejected(self) -> None:
        with self.assertRaises(registry.PolicyRegistryError):
            registry.register(registry.PolicySpec("", "1", FakePolicy))


class ContractTests(unittest.TestCase):
    def test_valid_policy(self) -> None:
        contract = contract_for(FakePolicy())
        self.assertEqual(contract["name"], "fake")
        self.assertEqual(contract["version"], "1")
        self.assertTrue(contract["sandboxed"])
        self.assertEqual(len(contract["fingerprint"]), 16)

    def test_fingerprint_is_stable_and_config_sensitive(self) -> None:
        first = fingerprint("fake", "1", {"a": 1})
        second = fingerprint("fake", "1", {"a": 1})
        third = fingerprint("fake", "1", {"a": 2})
        self.assertEqual(first, second)
        self.assertNotEqual(first, third)

    def test_missing_name_rejected(self) -> None:
        class NoName(StepPolicy):
            policy_name = ""
            policy_version = "1"

            def next_step(self):
                raise NotImplementedError

        with self.assertRaises(PolicyContractError):
            contract_for_class(NoName)

    def test_non_policy_rejected(self) -> None:
        with self.assertRaises(PolicyContractError):
            contract_for_class(object)

    def test_unserializable_config_rejected(self) -> None:
        class Weird(FakePolicy):
            policy_config = {"obj": object()}

        with self.assertRaises(PolicyContractError):
            contract_for(Weird())

    def test_builtin_classes_satisfy_contract(self) -> None:
        from agent.policies.egaa import EGAAPolicy
        from agent.policies.react import ReActPolicy

        for cls in (ReActPolicy, EGAAPolicy):
            info = contract_for_class(cls)
            self.assertTrue(info["name"])
            self.assertTrue(info["version"])


class EngineFrozenEventTests(unittest.TestCase):
    def test_run_engine_emits_policy_frozen(self) -> None:
        import agent.config as cfg
        import tempfile
        from pathlib import Path
        from agent.observability import trace_store

        class OneStep(StepPolicy):
            policy_name = "onestep"
            policy_version = "1"
            policy_config = {"k": 1}

            def __init__(self) -> None:
                self.messages: list[dict] = []

            def next_step(self):
                from agent.engine.events import StepDecision

                return StepDecision(kind="STOP", answer="done")

        with tempfile.TemporaryDirectory() as tmp:
            old = cfg.QQ_RUNTIME
            cfg.QQ_RUNTIME = Path(tmp)
            trace_store._current.set(None)
            try:
                from agent.engine.runner import run_engine

                run_engine(OneStep(), executor=None, channel="test")
                traces = trace_store.list_traces(limit=5)
                self.assertTrue(traces)
                data = trace_store.read_trace(traces[0]["trace_id"])
                types = [r["type"] for r in data["records"]]
                self.assertIn("policy.frozen", types)
                frozen = next(r for r in data["records"] if r["type"] == "policy.frozen")
                self.assertEqual(frozen["name"], "onestep")
                self.assertEqual(frozen["config"], {"k": 1})
            finally:
                trace_store._current.set(None)
                cfg.QQ_RUNTIME = old

    def test_engine_injects_ledger_callbacks(self) -> None:
        """策略拿账本信息只能通过引擎注入的回调，不能自己 import harness。"""
        from agent.engine.runner import run_engine

        class Probe(StepPolicy):
            policy_name = "probe"
            policy_version = "1"

            def __init__(self) -> None:
                self.messages: list[dict] = []

            def next_step(self):
                from agent.engine.events import StepDecision

                return StepDecision(kind="STOP", answer="ok")

        policy = Probe()
        run_engine(policy, executor=None, channel="")
        self.assertTrue(callable(getattr(policy, "ledger_status", None)))
        self.assertTrue(callable(getattr(policy, "ledger_intents", None)))
        self.assertEqual(policy.ledger_intents(), [])


if __name__ == "__main__":
    unittest.main()
