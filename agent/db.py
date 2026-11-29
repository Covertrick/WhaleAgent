"""统一的 SQLite 连接：WAL + busy_timeout。

默认 5s 超时会让并发写直接 500；WAL 允许读写并行，busy_timeout 让写等待而不是立刻报
``database is locked``。所有文件型 SQLite 都必须走这里。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any


def connect(
    path: Path | str,
    *,
    timeout: float = 5.0,
    check_same_thread: bool = True,
    wal: bool = True,
    **kwargs: Any,
) -> sqlite3.Connection:
    conn = sqlite3.connect(
        str(path),
        timeout=timeout,
        check_same_thread=check_same_thread,
        **kwargs,
    )
    if wal:
        # 顺序很重要：先设等待，再切 WAL——切 WAL 本身在并发写时可能短暂 locked
        for pragma in (
            "PRAGMA busy_timeout=5000",
            "PRAGMA journal_mode=WAL",
            "PRAGMA synchronous=NORMAL",
        ):
            try:
                conn.execute(pragma)
            except sqlite3.DatabaseError:
                pass
    return conn
