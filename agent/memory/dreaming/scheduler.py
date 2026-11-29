"""Dreaming 触发：增量阈值 + 空闲判定；真正入队交给 Worker。

不在这里跑整理，只决定「该不该整理」。默认受 QQ_MEMORY_DREAMING 开关保护。
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.memory.dreaming.schema import session
from agent.memory.dreaming.transcripts import TranscriptStore
from agent.memory.dreaming.worker import DreamingWorker

_WORKER: DreamingWorker | None = None
_LOCK = threading.Lock()
DEFAULT_THRESHOLD = 10


def enabled() -> bool:
    return (os.getenv("QQ_MEMORY_DREAMING") or "0").strip().lower() in (
        "1",
        "on",
        "true",
        "yes",
    )


def pending_events(db_path: Path | str, owner_id: str) -> int:
    tr = TranscriptStore(db_path)
    cursor = tr.get_meta(f"cursor:{owner_id}")
    with session(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM transcript_events WHERE owner_id=? AND ts>?",
            (str(owner_id), cursor),
        ).fetchone()
    return int(row[0] or 0)


def idle_minutes(db_path: Path | str, owner_id: str) -> float:
    """距该 owner 最后一次 transcript 的分钟数；没有记录返回 0。"""
    with session(db_path) as conn:
        row = conn.execute(
            "SELECT MAX(ts) FROM transcript_events WHERE owner_id=?", (str(owner_id),)
        ).fetchone()
    raw = str(row[0] or "")
    if not raw:
        return 0.0
    try:
        last = datetime.fromisoformat(raw)
    except ValueError:
        return 0.0
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - last).total_seconds() / 60.0)


def should_dream(
    db_path: Path | str,
    owner_id: str,
    *,
    threshold: int = DEFAULT_THRESHOLD,
    idle_after_minutes: float = 60.0,
) -> tuple[bool, str]:
    pending = pending_events(db_path, owner_id)
    if pending >= max(1, int(threshold)):
        return True, f"pending={pending}>=threshold={threshold}"
    idle = idle_minutes(db_path, owner_id)
    if pending > 0 and idle >= idle_after_minutes:
        return True, f"idle={idle:.0f}m>={idle_after_minutes:.0f}m pending={pending}"
    return False, f"pending={pending} idle={idle:.0f}m"


def worker_for(db_path: Path | str) -> DreamingWorker:
    global _WORKER
    with _LOCK:
        if _WORKER is None:
            _WORKER = DreamingWorker(db_path)
            _WORKER.start()
        return _WORKER


def reset_worker() -> None:
    """测试用：停掉单例。"""
    global _WORKER
    with _LOCK:
        if _WORKER is not None:
            _WORKER.stop()
            _WORKER = None


def maybe_schedule(
    run: Any,
    *,
    db_path: Path | str | None = None,
    threshold: int = DEFAULT_THRESHOLD,
    idle_after_minutes: float = 60.0,
) -> dict[str, Any]:
    """主对话路径调用：开关关闭或未达阈值时什么都不做。"""
    if not enabled():
        return {"scheduled": False, "reason": "disabled"}
    if db_path is None:
        from agent.config import MEMORY_DIR

        db_path = Path(MEMORY_DIR) / "dreaming.db"
    path = Path(db_path)
    if not path.is_file():
        return {"scheduled": False, "reason": "no_db"}
    owner = str(getattr(run, "user_id", "") or "")
    if not owner:
        return {"scheduled": False, "reason": "no_owner"}
    due, reason = should_dream(
        path, owner, threshold=threshold, idle_after_minutes=idle_after_minutes
    )
    if not due:
        return {"scheduled": False, "reason": reason}
    worker_for(path).enqueue(owner)
    return {"scheduled": True, "reason": reason}
