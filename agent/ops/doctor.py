"""`python -m agent.ops.doctor`：启动前自检，失败退出码非 0。"""

from __future__ import annotations

import json
import shutil
import socket
import sqlite3
import sys
from pathlib import Path
from typing import Any

MIN_PY = (3, 12)
MIN_DISK_MB = 100


def _check(name: str, ok: bool, detail: str, severity: str = "error") -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": detail, "severity": severity}


def check_python() -> dict[str, Any]:
    ok = sys.version_info[:2] >= MIN_PY
    return _check("python>=3.12", ok, sys.version.split()[0])


def check_secret(secret: str) -> dict[str, Any]:
    ok = bool((secret or "").strip())
    return _check(
        "QQ_ADMIN_SECRET",
        ok,
        "已配置" if ok else "未配置：控制台会拒绝启动",
    )


def check_runtime(root: Path) -> dict[str, Any]:
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".doctor-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return _check("runtime 可写", True, str(root))
    except OSError as exc:
        return _check("runtime 可写", False, f"{root}: {exc}")


def _roots(base: Path) -> list[Path]:
    roots = [base]
    nested = base / "qq"
    if nested.is_dir():
        roots.append(nested)
    return roots


def check_sqlite(root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for base in _roots(root):
        for path in sorted(base.rglob("*.db")):
            if "backups" in path.parts:
                continue
            key = path.resolve()
            if key in seen:
                continue
            seen.add(key)
            try:
                conn = sqlite3.connect(str(path), timeout=5)
                try:
                    result = conn.execute("PRAGMA quick_check").fetchone()
                    value = str(result[0]) if result else "unknown"
                    tables = conn.execute(
                        "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
                    ).fetchone()[0]
                finally:
                    conn.close()
                out.append(
                    _check(
                        f"sqlite:{path.relative_to(root)}".replace("\\", "/"),
                        value == "ok",
                        f"quick_check={value} tables={tables}",
                    )
                )
            except sqlite3.DatabaseError as exc:
                out.append(_check(f"sqlite:{path.name}", False, str(exc)))
    return out


def check_state_files(root: Path) -> dict[str, Any]:
    files: list[Path] = []
    for base in _roots(root):
        folder = base / "harness" / "obs" / "state"
        if folder.is_dir():
            files.extend(sorted(folder.glob("*.jsonl")))
    bad = 0
    for path in files:
        try:
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if lines:
                json.loads(lines[-1])
        except (OSError, json.JSONDecodeError):
            bad += 1
    return _check(
        "state 快照可解析",
        bad == 0,
        f"files={len(files)} bad={bad}" if files else "没有快照（尚未产生状态）",
        severity="warn" if not files else "error",
    )


def check_dreaming(root: Path) -> dict[str, Any]:
    path = next(
        (base / "memory" / "dreaming.db" for base in _roots(root) if (base / "memory" / "dreaming.db").is_file()),
        None,
    )
    if path is None:
        return _check("dreaming schema", True, "未启用（无 dreaming.db）", severity="warn")
    try:
        conn = sqlite3.connect(str(path), timeout=5)
        try:
            columns = {
                row[1] for row in conn.execute("PRAGMA table_info(memory_versions)")
            }
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        return _check("dreaming schema", False, str(exc))
    if not columns:
        return _check("dreaming schema", False, "没有 memory_versions 表")
    ok = "status" in columns
    return _check(
        "dreaming schema",
        ok,
        "status 列存在" if ok else "缺少 status 列（S6 迁移未执行）",
    )


def check_port(port: int) -> dict[str, Any]:
    if not port:
        return _check("admin 端口", True, "未配置（自动分配）", severity="warn")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", int(port)))
        return _check(f"端口 {port}", True, "可绑定")
    except OSError as exc:
        return _check(f"端口 {port}", False, f"被占用或不可绑定: {exc}", severity="warn")
    finally:
        sock.close()


def check_disk(root: Path) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(str(root))
        free_mb = usage.free // (1024 * 1024)
        return _check("磁盘余量", free_mb >= MIN_DISK_MB, f"free={free_mb}MB")
    except OSError as exc:
        return _check("磁盘余量", False, str(exc), severity="warn")


def run_checks(
    root: Path | None = None,
    *,
    secret: str | None = None,
    port: int | None = None,
) -> list[dict[str, Any]]:
    from agent.config import ADMIN_PORT, ADMIN_SECRET, RUNTIME_DIR

    base = Path(root or RUNTIME_DIR)
    checks = [
        check_python(),
        check_secret(ADMIN_SECRET if secret is None else secret),
        check_runtime(base),
        check_state_files(base),
        check_dreaming(base),
        check_port(ADMIN_PORT if port is None else port),
        check_disk(base),
    ]
    checks.extend(check_sqlite(base))
    return checks


def main() -> int:
    checks = run_checks()
    errors = 0
    for item in checks:
        mark = "OK  " if item["ok"] else ("FAIL" if item["severity"] == "error" else "WARN")
        print(f"[{mark}] {item['name']}: {item['detail']}")
        if not item["ok"] and item["severity"] == "error":
            errors += 1
    print(f"\n{len(checks)} 项检查，{errors} 个错误")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
