"""Release 资产静态检查：镜像/CI/compose 存在且关键约束不丢。"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ReleaseFilesTests(unittest.TestCase):
    def test_files_exist(self) -> None:
        for name in (
            "Dockerfile",
            "docker-compose.yml",
            ".dockerignore",
            "docs/engineering/ci.yml.example",
            "pyrightconfig.json",
            "requirements.txt",
        ):
            self.assertTrue((ROOT / name).is_file(), name)

    def test_ci_example_or_workflow(self) -> None:
        """CI 文件可能因 token 无 workflow scope 以示例形式提供。"""
        candidates = (
            ROOT / ".github/workflows/ci.yml",
            ROOT / "docs/engineering/ci.yml.example",
        )
        path = next((p for p in candidates if p.is_file()), None)
        self.assertIsNotNone(path, "缺少 CI 配置")
        text = path.read_text(encoding="utf-8")
        self.assertIn("windows-latest", text)
        self.assertIn("ubuntu-latest", text)
        self.assertIn("python -m unittest discover", text)
        self.assertIn("agent.ops.doctor", text)

    def test_dockerfile_non_root_and_healthcheck(self) -> None:
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER whale", text)
        self.assertIn("HEALTHCHECK", text)
        self.assertIn("python:3.12", text)

    def test_ci_matrix_and_tests(self) -> None:
        path = ROOT / "docs/engineering/ci.yml.example"
        text = path.read_text(encoding="utf-8")
        self.assertIn("windows-latest", text)
        self.assertIn("ubuntu-latest", text)
        self.assertIn("python -m unittest discover", text)
        self.assertIn("agent.ops.doctor", text)

    def test_compose_has_service_and_healthcheck(self) -> None:
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML 未安装")
        data = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        service = data["services"]["whaleagent"]
        self.assertIn("healthcheck", service)
        self.assertTrue(service["volumes"])
        self.assertIn("8787:8787", service["ports"])


if __name__ == "__main__":
    unittest.main()
