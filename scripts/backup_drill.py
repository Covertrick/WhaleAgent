"""备份/恢复演练：可一键重放 Gate 8 的证据。

    python -m scripts.backup_drill

流程：create → verify → restore 到临时目录 → 比较文件数与抽样 sha256。
任何不一致以非零退出。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from agent.ops import backup


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def drill(source: Path | None = None, *, sample: int = 5) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        created = backup.create(root=source, out_dir=tmp_path / "backups")
        report = backup.verify(created)
        restore_root = tmp_path / "restore-root"
        restore_root.mkdir()
        backup.restore(created, root=restore_root, force=True)

        backup_files = [item for item in _files(created) if item.name != backup.MIN_MANIFEST]
        restored_files = _files(restore_root)
        samples = backup_files[:sample]
        mismatched = []
        for path in samples:
            rel = path.relative_to(created)
            target = restore_root / rel
            if not target.is_file() or _sha256(target) != _sha256(path):
                mismatched.append(str(rel))

        return {
            "backup_dir": str(created),
            "files": len(backup_files),
            "restored_files": len(restored_files),
            "verify_ok": bool(report.get("ok")),
            "sample_checked": len(samples),
            "mismatched": mismatched,
            "ok": bool(report.get("ok"))
            and len(backup_files) == len(restored_files)
            and not mismatched,
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="保留临时目录（调试用）")
    args = parser.parse_args()
    result = drill()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
