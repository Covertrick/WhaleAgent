"""源码卫生：无 BOM、可被 ast 解析。"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class SourceHygieneTests(unittest.TestCase):
    def test_no_bom(self) -> None:
        bad = []
        for root in ("agent", "tests", "scripts", "evals"):
            for path in ROOT.glob(f"{root}/**/*.py"):
                if path.read_bytes().startswith(b"\xef\xbb\xbf"):
                    bad.append(str(path.relative_to(ROOT)))
        self.assertEqual(bad, [])

    def test_all_parse(self) -> None:
        bad = []
        for path in ROOT.glob("agent/**/*.py"):
            try:
                ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError as exc:
                bad.append(f"{path.relative_to(ROOT)}: {exc}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
