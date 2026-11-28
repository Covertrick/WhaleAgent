"""R2 后半：Vault 来源哈希与 evidence 事件。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import agent.config as cfg
from agent.knowledge import evidence
from agent.observability import trace_store
from agent.vault.index import VaultIndex


class VaultHashTests(unittest.TestCase):
    def setUp(self) -> None:
        # VaultIndex 的连接不在 with 块结束时关闭（sqlite3 语义），
        # Windows 上会锁住临时库；这里不测清理，允许忽略。
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.index = VaultIndex(db_path=Path(self._tmp.name) / "vault.db")
        self.index._vindex = None

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _upsert(self, path: str, text: str, *, mtime: float = 1.0) -> None:
        self.index.upsert_file(
            rel_path=path,
            title=Path(path).stem,
            tags=["项目"],
            chunks=[text],
            mtime=mtime,
            content=text,
        )

    def test_search_exposes_source_hash(self) -> None:
        self._upsert("项目/上线窗口.md", "上线窗口改到周五晚上九点")
        hits = self.index.search("上线窗口", top_k=3, min_score=0.0)
        self.assertTrue(hits)
        self.assertEqual(len(hits[0].source_hash), 64)
        self.assertTrue(hits[0].revision)

    def test_hash_changes_with_content(self) -> None:
        self._upsert("a.md", "内容一")
        first = self.index.search("内容一", top_k=1, min_score=0.0)[0].source_hash
        self._upsert("a.md", "内容二", mtime=2.0)
        second = self.index.search("内容二", top_k=1, min_score=0.0)[0].source_hash
        self.assertNotEqual(first, second)

    def test_same_content_same_hash(self) -> None:
        self._upsert("b.md", "不变的内容")
        first = self.index.list_files()[0]["source_hash"]
        self._upsert("b.md", "不变的内容", mtime=9.0)
        second = self.index.list_files()[0]["source_hash"]
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)

    def test_list_files_has_hash(self) -> None:
        self._upsert("c.md", "随便")
        row = self.index.list_files()[0]
        self.assertIn("source_hash", row)
        self.assertEqual(len(row["source_hash"]), 64)


class EvidenceEventTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(self._tmp.name)
        trace_store._current.set(None)
        evidence.reset()

    def tearDown(self) -> None:
        trace_store._current.set(None)
        evidence.reset()
        cfg.QQ_RUNTIME = self._old
        self._tmp.cleanup()

    def _hit(self, sha: str, path: str = "项目/上线窗口.md"):
        return SimpleNamespace(path=path, source_hash=sha, revision="1.0")

    def _capture(self, fn):
        writer = trace_store.start_trace(trace_id="t-ev", channel="test", text="x")
        writer.begin()
        try:
            fn()
        finally:
            writer.end(status="succeeded", termination="STOP", reply="ok", rounds=1)
            trace_store.release_if_finished(writer)
        return [r["type"] for r in trace_store.read_trace("t-ev")["records"]]

    def test_read_emits_event_and_returns_ref(self) -> None:
        refs: list[dict] = []
        types = self._capture(lambda: refs.extend(evidence.record_read([self._hit("a" * 64)], query="上线窗口")))
        self.assertIn("evidence.read", types)
        self.assertEqual(refs[0]["status"], "VALID")
        self.assertTrue(refs[0]["evidence_id"].startswith("ev:"))

    def test_same_hash_does_not_emit_stale(self) -> None:
        def run() -> None:
            evidence.record_read([self._hit("a" * 64)])
            evidence.record_read([self._hit("a" * 64)])

        types = self._capture(run)
        self.assertEqual(types.count("evidence.read"), 2)
        self.assertNotIn("evidence.stale", types)

    def test_changed_hash_emits_stale_then_refreshed(self) -> None:
        def run() -> None:
            evidence.record_read([self._hit("a" * 64)])
            evidence.record_read([self._hit("b" * 64)])

        types = self._capture(run)
        self.assertIn("evidence.stale", types)
        self.assertIn("evidence.refreshed", types)
        self.assertLess(types.index("evidence.stale"), types.index("evidence.refreshed"))

    def test_reset_clears_registry(self) -> None:
        evidence.record_read([self._hit("a" * 64)])
        evidence.reset()
        refs = evidence.record_read([self._hit("b" * 64)])
        self.assertEqual(refs[0]["status"], "VALID")


class EvidenceQueryTests(unittest.TestCase):
    def test_board_from_records(self) -> None:
        from agent.state.query import evidence_from_records

        records = [
            {
                "type": "evidence.read",
                "evidence_id": "ev:abc:path.md",
                "path": "path.md",
                "source_hash": "a" * 64,
                "revision": "1.0",
                "query": "上线窗口",
                "ts": "t1",
            },
            {"type": "evidence.stale", "path": "path.md", "old_hash": "a" * 64, "new_hash": "b" * 64, "ts": "t2"},
            {"type": "evidence.refreshed", "path": "path.md", "new_hash": "b" * 64, "ts": "t3"},
        ]
        board = evidence_from_records(records)
        self.assertTrue(board["recorded"])
        self.assertEqual(board["items"][0]["source_hash"], "a" * 64)
        self.assertEqual([t["type"] for t in board["timeline"]], ["evidence.read", "evidence.stale", "evidence.refreshed"])

    def test_empty_board_is_marked(self) -> None:
        from agent.state.query import evidence_from_records

        board = evidence_from_records([])
        self.assertFalse(board["recorded"])
        self.assertIn("没有 evidence 事件", board["note"])


if __name__ == "__main__":
    unittest.main()
