"""会话级状态机：渲染进 system，且能整体关闭。"""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from agent.memory import session_state


class SessionStateTests(unittest.TestCase):
    def setUp(self) -> None:
        session_state.clear_all()

    def tearDown(self) -> None:
        session_state.clear_all()

    def test_scope_split_rendered(self) -> None:
        key = "web:s1"
        session_state.ingest(key, "数据库先用 SQLite。")
        session_state.ingest(key, "数据库改成 PostgreSQL。")
        session_state.ingest(key, "但是本地测试还是需要 SQLite。")
        block = session_state.render_block(key)
        self.assertIn("当前任务状态", block)
        self.assertIn("production", block)
        self.assertIn("test", block)
        self.assertIn("PostgreSQL", block)

    def test_empty_session_renders_nothing(self) -> None:
        self.assertEqual(session_state.render_block("web:empty"), "")

    def test_disabled_by_env(self) -> None:
        with patch.dict(os.environ, {"QQ_STATE_MEMORY": "0"}):
            session_state.ingest("web:s2", "数据库用 SQLite。")
            self.assertEqual(session_state.render_block("web:s2"), "")

    def test_reset_clears_state(self) -> None:
        session_state.ingest("web:s3", "数据库用 SQLite。")
        self.assertIn("SQLite", session_state.render_block("web:s3"))
        session_state.reset("web:s3")
        self.assertEqual(session_state.render_block("web:s3"), "")

    def test_web_spec_carries_state_block(self) -> None:
        from agent.channel import web

        session_state.clear_all()
        with patch.object(web, "build_system_prompt", lambda _ctx: "SYS"):
            web.build_web_spec("t9", "数据库先用 SQLite。")
            spec = web.build_web_spec("t9", "数据库改成 PostgreSQL。")
        self.assertIn("SYS", spec.system)
        self.assertIn("PostgreSQL", spec.system)
        self.assertIn("当前任务状态", spec.system)


if __name__ == "__main__":
    unittest.main()
