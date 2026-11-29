"""备份/恢复：先校验哈希，再动数据；恢复前自动做安全备份。"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PATTERNS = ("harness/**/*.json", "harness/**/*.jsonl", "memory/**/*.md")
MIN_MANIFEST = "manifest.json"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _collect(root: Path) -> list[Path]:
    files: list[Path] = []
    bases = [root]
    if (root / "qq").is_dir():
        bases.append(root / "qq")
    for base in bases:
        for pattern in PATTERNS:
            files.extend(p for p in base.glob(pattern) if p.is_file())
        files.extend(p for p in base.rglob("*.db") if p.is_file())
    seen: set[Path] = set()
    out: list[Path] = []
    for path in sorted(files):
        if path in seen or "backups" in path.parts:
            continue
        seen.add(path)
        out.append(path)
    return out


def create(root: Path | None = None, out_dir: Path | None = None) -> Path:
    """把运行时数据备份到 out_dir/whaleagent-backup-<ts>/，返回备份目录。"""
    from agent.config import RUNTIME_DIR

    base = Path(root or RUNTIME_DIR)
    target_root = Path(out_dir or (base / "backups"))
    target = target_root / f"whaleagent-backup-{_now()}"
    target.mkdir(parents=True, exist_ok=False)
    entries: list[dict[str, Any]] = []
    for path in _collect(base):
        rel = path.relative_to(base)
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".db":
            src = sqlite3.connect(str(path), timeout=10)
            try:
                dst = sqlite3.connect(str(dest))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
        else:
            shutil.copy2(path, dest)
        entries.append(
            {"path": str(rel).replace("\\", "/"), "sha256": _sha256(dest), "size": dest.stat().st_size}
        )
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "root": str(base),
        "count": len(entries),
        "files": entries,
    }
    (target / MIN_MANIFEST).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return target


def verify(backup_dir: Path) -> dict[str, Any]:
    manifest_path = Path(backup_dir) / MIN_MANIFEST
    if not manifest_path.is_file():
        raise FileNotFoundError(f"缺少 {MIN_MANIFEST}: {backup_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    missing: list[str] = []
    mismatched: list[str] = []
    for entry in manifest.get("files") or []:
        path = Path(backup_dir) / entry["path"]
        if not path.is_file():
            missing.append(entry["path"])
        elif _sha256(path) != entry["sha256"]:
            mismatched.append(entry["path"])
    return {
        "ok": not missing and not mismatched,
        "count": len(manifest.get("files") or []),
        "missing": missing[:10],
        "mismatched": mismatched[:10],
    }


def restore(backup_dir: Path, root: Path | None = None, *, force: bool = False) -> dict[str, Any]:
    """恢复：先 verify，再安全检查，再自动备份当前数据，最后覆盖。"""
    from agent.config import RUNTIME_DIR

    report = verify(backup_dir)
    if not report["ok"]:
        raise ValueError(f"备份校验失败: {report}")
    base = Path(root or RUNTIME_DIR)
    manifest = json.loads((Path(backup_dir) / MIN_MANIFEST).read_text(encoding="utf-8"))
    targets = [base / entry["path"] for entry in manifest["files"]]
    occupied = [t for t in targets if t.exists()]
    if occupied and not force:
        raise FileExistsError(
            f"目标已有 {len(occupied)} 个同名文件，拒绝覆盖；确认后加 --force"
        )
    safety = create(base, base / "backups") if occupied else None
    restored = 0
    for entry in manifest["files"]:
        src = Path(backup_dir) / entry["path"]
        dest = base / entry["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        restored += 1
    return {
        "restored": restored,
        "safety_backup": str(safety) if safety else "",
        "backup": str(backup_dir),
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="agent.ops.backup")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create_p = sub.add_parser("create")
    create_p.add_argument("--out", default="")
    verify_p = sub.add_parser("verify")
    verify_p.add_argument("dir")
    restore_p = sub.add_parser("restore")
    restore_p.add_argument("dir")
    restore_p.add_argument("--force", action="store_true")
    args = parser.parse_args()

    if args.cmd == "create":
        target = create(out_dir=Path(args.out) if args.out else None)
        print(f"备份完成: {target}")
        return 0
    if args.cmd == "verify":
        report = verify(Path(args.dir))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    result = restore(Path(args.dir), force=args.force)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
