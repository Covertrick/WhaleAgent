"""备份演练脚本自检：合成运行时，不碰真实数据。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.backup_drill import drill


class DrillTests(unittest.TestCase):
    def test_drill_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "runtime"
            (source / "harness" / "runs").mkdir(parents=True)
            (source / "harness" / "runs" / "a.json").write_text('{"run":"a"}', encoding="utf-8")
            (source / "memory").mkdir()
            (source / "memory" / "notes.json").write_text('{"notes":[]}', encoding="utf-8")
            result = drill(source)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["files"], result["restored_files"])
            self.assertGreaterEqual(result["files"], 1)
            self.assertEqual(result["mismatched"], [])

    def test_tampered_backup_detected(self) -> None:
        from agent.ops import backup

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "runtime"
            (source / "harness" / "runs").mkdir(parents=True)
            (source / "harness" / "runs" / "x.json").write_text("a", encoding="utf-8")
            created = backup.create(root=source, out_dir=Path(tmp) / "backups")
            (created / "harness" / "runs" / "x.json").write_text("b", encoding="utf-8")
            report = backup.verify(created)
            self.assertFalse(report["ok"])
            self.assertIn("harness/runs/x.json", report["mismatched"])


if __name__ == "__main__":
    unittest.main()
