"""交接清单引用的文件/模块必须真实存在。"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECKLIST = ROOT / "docs" / "release" / "handoff-checklist.md"


class ChecklistTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = CHECKLIST.read_text(encoding="utf-8")

    def test_referenced_files_exist(self) -> None:
        for rel in (
            "requirements.txt",
            "tests/admin/test_routes_optional.py",
            "tests/admin/test_auth.py",
            "tests/admin/test_preview_security.py",
            "e2e/playwright.config.ts",
            "e2e/screenshots.mjs",
            "Dockerfile",
            "docker-compose.yml",
            "docs/engineering/ci.yml.example",
            "docs/adr/0001-executable-plannode.md",
            "agent/observability/daily_report.py",
            "agent/ops/doctor.py",
            "agent/ops/backup.py",
        ):
            self.assertTrue((ROOT / rel).is_file(), rel)

    def test_python_modules_importable(self) -> None:
        for module in (
            "agent.observability.daily_report",
            "agent.ops.doctor",
            "agent.ops.backup",
            "agent.admin.preview",
        ):
            self.assertIsNotNone(importlib.util.find_spec(module), module)

    def test_health_path_matches_dockerfile(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("/health", dockerfile)
        server = (ROOT / "agent" / "admin" / "server.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/health")', server)

    def test_no_rc_tag_claimed(self) -> None:
        self.assertIn("7 BLOCKED", self.text)
        self.assertIn("RC tag 由 CI 全绿后创建", self.text)


if __name__ == "__main__":
    unittest.main()
