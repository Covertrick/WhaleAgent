"""压缩：token 估算、结构化状态、约束保留。不调用模型。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.compaction import state as S
from agent.compaction import tokens as T
from agent.compaction.compactor import ContextCompactor
from evals.compaction.dataset import build_case


class TokenTests(unittest.TestCase):
    def setUp(self) -> None:
        T.reset()

    def test_empty_is_zero(self) -> None:
        self.assertEqual(T.count_text(""), 0)

    def test_cjk_costs_more_per_char(self) -> None:
        cjk = T.count_text("这是一个中文句子用来测试分词")
        ascii_ = T.count_text("this is an english sentence for testing")
        self.assertGreater(cjk / 13, ascii_ / 40)

    def test_messages_include_overhead(self) -> None:
        one = T.count_messages([{"role": "user", "content": "hi"}])
        none_ = T.count_messages([])
        self.assertGreater(one, none_)

    def test_calibrate_moves_ratio(self) -> None:
        before = T.ratio()
        T.calibrate(estimated=100, actual=150)
        self.assertLessEqual(before, T.ratio())
        self.assertGreater(T.ratio(), 1.0)

    def test_calibrate_ignores_absurd_samples(self) -> None:
        T.calibrate(estimated=100, actual=10000)
        self.assertEqual(T.ratio(), 1.0)


class StateTests(unittest.TestCase):
    def test_constraints_only_from_user_messages(self) -> None:
        messages = [
            {"role": "assistant", "content": "你必须先读资料。"},
            {"role": "user", "content": "不要改写时间格式。"},
        ]
        found = S.extract_constraints(messages)
        self.assertEqual(found, ["不要改写时间格式。"])

    def test_quoted_sentence_is_not_split(self) -> None:
        text = "务必在草稿里保留「索引：已勾选。」这一行的原样措辞。"
        sentences = S._sentences(text)
        self.assertEqual(len(sentences), 1)
        self.assertIn("已勾选。」这一行", sentences[0])

    def test_extract_facts_picks_timestamps_and_paths(self) -> None:
        messages = [
            {"role": "tool", "content": "截止 2026-12-05T21:00:00+08:00 已确认。"},
            {"role": "tool", "content": "写入 vault/项目/上线窗口.md 成功。"},
            {"role": "tool", "content": "这是一段没有结构的闲聊。"},
        ]
        facts = S.extract_facts(messages)
        self.assertEqual(len(facts), 2)
        self.assertTrue(any("2026-12-05" in f for f in facts))
        self.assertTrue(any("上线窗口.md" in f for f in facts))

    def test_render_keeps_all_constraints(self) -> None:
        state = S.CompressionState(
            goal="整理资料",
            constraints=[f"约束{i}" for i in range(20)],
        )
        block = state.to_block()
        for i in range(20):
            self.assertIn(f"约束{i}", block)


class CompactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.case = build_case("t")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _compactor(self, *, summarizer=None, mode: str = "structured"):
        compactor = ContextCompactor(
            self.root / "transcripts",
            self.root / "results",
            summarizer=summarizer,
        )
        self._mode = mode
        return compactor

    def _blob(self, messages: list) -> str:
        return json.dumps(messages, ensure_ascii=False, default=str)

    def test_structured_keeps_constraints_with_empty_summary(self) -> None:
        compactor = self._compactor(summarizer=lambda _m: "")
        messages = json.loads(json.dumps(self.case["messages"]))
        out = compactor.compact_structured(messages, self.case["request"])
        blob = self._blob(out)
        for constraint in self.case["constraints"]:
            self.assertIn(constraint, blob)
        self.assertIn(S.STATE_MARKER, blob)

    def test_legacy_drops_middle_constraints(self) -> None:
        compactor = self._compactor(summarizer=lambda _m: "")
        messages = json.loads(json.dumps(self.case["messages"]))
        self.assertGreater(len(compactor.write_transcript(messages).name), 0)
        out = compactor.compact_history(messages, self.case["request"])
        blob = self._blob(out)
        kept = sum(1 for c in self.case["constraints"] if c in blob)
        self.assertEqual(kept, 0)

    def test_prepare_triggers_structured_under_token_limit(self) -> None:
        compactor = self._compactor(summarizer=lambda _m: "")
        compactor.CONTEXT_TOKEN_LIMIT = 1
        messages = json.loads(json.dumps(self.case["messages"]))
        out = compactor.prepare(messages, self.case["request"])
        self.assertLess(len(out), len(self.case["messages"]))
        self.assertIn(S.STATE_MARKER, self._blob(out))

    def test_prepare_does_nothing_when_under_limit(self) -> None:
        compactor = self._compactor()
        compactor.CONTEXT_TOKEN_LIMIT = 10**9
        messages = json.loads(json.dumps(self.case["messages"]))
        out = compactor.prepare(messages, self.case["request"])
        self.assertEqual(len(out), len(messages))

    def test_state_message_carries_transcript_path(self) -> None:
        compactor = self._compactor(summarizer=lambda _m: "摘要")
        transcript = compactor.write_transcript(self.case["messages"])
        state = S.extract_state(self.case["messages"], request=self.case["request"])
        message = compactor.state_message(
            state, "摘要", self.case["request"], transcript
        )
        self.assertIn(str(transcript), message["content"])
        self.assertIn(S.STATE_MARKER, message["content"])


if __name__ == "__main__":
    unittest.main()
