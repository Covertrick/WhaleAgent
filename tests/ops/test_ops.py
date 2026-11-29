"""S7：doctor、备份/恢复、JSON 日志。"""

from __future__ import annotations

import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from agent.ops import backup, doctor
from agent.ops.logging import JsonFormatter, bind_run


def _make_runtime(root: Path) -> None:
    (root / "harness" / "runs").mkdir(parents=True)
    (root / "harness" / "runs" / "run_1.json").write_text(
        json.dumps({"run_id": "run_1", "user_id": "u1"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (root / "memory").mkdir()
    (root / "memory" / "pref.md").write_text("---\ntype: user\n---\n简短\n", encoding="utf-8")
    conn = sqlite3.connect(str(root / "vault.db"))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO t (id) VALUES (1)")
    conn.commit()
    conn.close()


class DoctorTests(unittest.TestCase):
    def test_checks_on_fresh_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_runtime(root)
            checks = doctor.run_checks(root, secret="s3cret", port=0)
            by_name = {c["name"]: c for c in checks}
            self.assertTrue(by_name["python>=3.12"]["ok"])
            self.assertTrue(by_name["QQ_ADMIN_SECRET"]["ok"])
            self.assertTrue(by_name["runtime 可写"]["ok"])
            self.assertTrue(by_name["sqlite:vault.db"]["ok"])
            self.assertTrue(by_name["磁盘余量"]["ok"])

    def test_missing_secret_is_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            checks = doctor.run_checks(Path(tmp), secret="", port=0)
            item = next(c for c in checks if c["name"] == "QQ_ADMIN_SECRET")
            self.assertFalse(item["ok"])
            self.assertEqual(item["severity"], "error")

    def test_broken_db_is_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "broken.db"
            bad.write_bytes(b"not a database")
            checks = doctor.run_checks(root, secret="x", port=0)
            self.assertFalse(next(c for c in checks if c["name"] == "sqlite:broken.db")["ok"])


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "runtime"
        _make_runtime(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_create_and_verify(self) -> None:
        target = backup.create(self.root, Path(self._tmp.name) / "out")
        report = backup.verify(target)
        self.assertTrue(report["ok"], report)
        self.assertGreaterEqual(report["count"], 3)
        manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["count"], report["count"])

    def test_tamper_detected(self) -> None:
        target = backup.create(self.root, Path(self._tmp.name) / "out")
        victim = target / "memory" / "pref.md"
        victim.write_text("tampered", encoding="utf-8")
        self.assertFalse(backup.verify(target)["ok"])

    def test_restore_roundtrip(self) -> None:
        target = backup.create(self.root, Path(self._tmp.name) / "out")
        original = (self.root / "memory" / "pref.md").read_text(encoding="utf-8")
        (self.root / "memory" / "pref.md").write_text("changed", encoding="utf-8")
        backup.restore(target, self.root, force=True)
        self.assertEqual((self.root / "memory" / "pref.md").read_text(encoding="utf-8"), original)

    def test_restore_refuses_without_force(self) -> None:
        target = backup.create(self.root, Path(self._tmp.name) / "out")
        with self.assertRaises(FileExistsError):
            backup.restore(target, self.root)

    def test_restore_creates_safety_backup(self) -> None:
        target = backup.create(self.root, Path(self._tmp.name) / "out")
        result = backup.restore(target, self.root, force=True)
        self.assertTrue(result["safety_backup"])
        self.assertTrue(Path(result["safety_backup"]).is_dir())

    def test_restore_rejects_broken_backup(self) -> None:
        target = backup.create(self.root, Path(self._tmp.name) / "out")
        (target / "memory" / "pref.md").write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            backup.restore(target, self.root, force=True)


class LoggingTests(unittest.TestCase):
    def test_json_formatter_fields(self) -> None:
        bind_run("run_42")
        record = logging.LogRecord(
            name="whaleagent.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello %s",
            args=("world",),
            exc_info=None,
        )
        payload = json.loads(JsonFormatter().format(record))
        self.assertEqual(payload["level"], "INFO")
        self.assertEqual(payload["msg"], "hello world")
        self.assertEqual(payload["run_id"], "run_42")
        self.assertIn("ts", payload)


if __name__ == "__main__":
    unittest.main()
