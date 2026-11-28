"""Task State Memory Engine：作用域拆分、覆盖、约束、预算。不调用模型。"""

from __future__ import annotations

import unittest

from agent.memory.state_engine import (
    TaskStateEngine,
    detect_scope,
    extract_claims,
    normalize_key,
)


class ExtractionTests(unittest.TestCase):
    def test_normalize_key(self) -> None:
        self.assertEqual(normalize_key("数据库改成 PostgreSQL"), "database")
        self.assertEqual(normalize_key("负责人是张三"), "owner")
        self.assertEqual(normalize_key("随便聊聊"), "")

    def test_scope(self) -> None:
        self.assertEqual(detect_scope("本地测试用 SQLite"), "test")
        self.assertEqual(detect_scope("线上用 PostgreSQL"), "production")
        self.assertEqual(detect_scope("数据库用 MySQL"), "default")

    def test_clause_level_multiple_facts(self) -> None:
        claims = extract_claims("语言用 Python，数据库先用 SQLite")
        pairs = {(c.key, c.value) for c in claims if c.kind == "fact"}
        self.assertIn(("language", "Python"), pairs)
        self.assertIn(("database", "SQLite"), pairs)

    def test_ellipsis_inherits_last_key(self) -> None:
        claims = extract_claims(
            "本地测试还是用 SQLite", last_key="database"
        )
        self.assertEqual([(c.key, c.value, c.scope) for c in claims], [("database", "SQLite", "test")])

    def test_negative_constraint(self) -> None:
        claims = extract_claims("数据库不要用 MySQL")
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0].kind, "constraint")
        self.assertEqual(claims[0].polarity, -1)
        self.assertEqual(claims[0].value, "MySQL")

    def test_bare_constraint_needs_context(self) -> None:
        # 没有实体也没有上文时，不猜——这是规则抽取的已知边界
        self.assertEqual(extract_claims("不要用 MySQL"), [])


class StateEngineTests(unittest.TestCase):
    def _run(self, turns: list[str]) -> TaskStateEngine:
        engine = TaskStateEngine()
        for index, text in enumerate(turns, start=1):
            engine.ingest(text, index)
        return engine

    def test_scope_refinement_splits_default(self) -> None:
        """用户给的例子：默认库被本地测试库挤成生产库。"""
        engine = self._run(
            [
                "语言用 Python，数据库先用 SQLite。",
                "数据库改成 PostgreSQL。",
                "但是本地测试还是需要 SQLite。",
            ]
        )
        facts = engine.state.active_facts()
        self.assertEqual(facts.get("database@production"), "PostgreSQL")
        self.assertEqual(facts.get("database@test"), "SQLite")
        self.assertNotIn("database@default", facts)
        reasons = [x["reason"] for x in engine.state.superseded]
        self.assertIn("scope_refinement", reasons)

    def test_production_overrides_default(self) -> None:
        """default 是生产值的一种说法；出现 production 时它应被取代而不是并存。"""
        engine = self._run(
            ["数据库先用 SQLite。", "生产环境改成 PostgreSQL。", "本地测试还是需要 SQLite。"]
        )
        facts = engine.state.active_facts()
        self.assertEqual(facts.get("database@production"), "PostgreSQL")
        self.assertEqual(facts.get("database@test"), "SQLite")
        self.assertNotIn("database@default", facts)

    def test_value_change_supersedes(self) -> None:
        engine = self._run(["数据库用 SQLite。", "数据库改成 PostgreSQL。"])
        facts = engine.state.active_facts()
        self.assertEqual(facts.get("database@default"), "PostgreSQL")
        self.assertEqual(engine.state.superseded[0]["value"], "SQLite")

    def test_correction_marks_reason(self) -> None:
        engine = self._run(["负责人是李四。", "说错了，负责人是张三。"])
        self.assertEqual(engine.state.active_facts()["owner@default"], "张三")
        self.assertEqual(engine.state.superseded[0]["reason"], "correction")

    def test_negative_constraints_accumulate(self) -> None:
        engine = self._run(["数据库不要用 MySQL。", "数据库不要用 MariaDB。"])
        values = {v for k, v, p in engine.state.active_constraints() if k == "database" and p < 0}
        self.assertEqual(values, {"MySQL", "MariaDB"})

    def test_positive_constraint_replaces(self) -> None:
        engine = self._run(["缓存必须用 Redis。", "缓存必须用 Memcached。"])
        positives = [v for k, v, p in engine.state.active_constraints() if p > 0]
        self.assertEqual(positives, ["Memcached"])

    def test_answer_reports_tokens(self) -> None:
        engine = self._run(["数据库用 SQLite。"])
        answer = engine.answer("现在用什么数据库？")
        self.assertEqual(answer["facts"]["database@default"], "SQLite")
        self.assertGreater(answer["context_tokens"], 0)

    def test_budget_never_drops_constraints(self) -> None:
        engine = TaskStateEngine()
        engine.ingest("数据库不要用 MySQL。", 1)
        facts = [
            ("语言用 Python", 2),
            ("框架用 FastAPI", 3),
            ("缓存用 Redis", 4),
            ("队列用 Kafka", 5),
            ("模型用 DeepSeek", 6),
            ("检索用混合方案", 7),
            ("负责人是张三", 8),
            ("预算上限 12 万", 9),
        ]
        for text, turn in facts:
            engine.ingest(text + "。", turn)
        rendered = engine.render(budget_tokens=25)
        self.assertIn("不可违反", rendered)
        self.assertIn("MySQL", rendered)
        self.assertLess(len(rendered.splitlines()), 12)

    def test_events_recorded(self) -> None:
        engine = self._run(["数据库用 SQLite。", "随便聊聊。"])
        self.assertEqual(len(engine.state.events), 2)
        self.assertEqual(engine.state.events[1]["claims"], 0)


if __name__ == "__main__":
    unittest.main()
