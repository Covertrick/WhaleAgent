"""异步 Dreaming Worker：后台线程 + 队列 + 单次预算。

不阻塞主对话；同一 owner 串行；失败只记录，不影响主流程。
"""

from __future__ import annotations

import os
import queue
import threading
import time
from pathlib import Path
from typing import Any


class DreamingWorker:
    def __init__(
        self,
        db_path: Path | str,
        *,
        budget_events: int = 200,
        poll_interval: float = 0.5,
    ) -> None:
        self.db_path = Path(db_path)
        self.budget_events = int(budget_events)
        self.poll_interval = float(poll_interval)
        mode = (os.getenv("QQ_MEMORY_CONSOLIDATE") or "rules").strip().lower()
        self.consolidate = "llm" if mode == "llm" else "rules"
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last: dict[str, Any] = {}

    def enqueue(self, owner_id: str) -> None:
        self._queue.put(str(owner_id))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="dreaming-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._last)

    def _loop(self) -> None:
        from agent.memory.dreaming.pipeline import DreamingPipeline

        pipeline = DreamingPipeline(self.db_path)
        while not self._stop.is_set():
            try:
                owner = self._queue.get(timeout=self.poll_interval)
            except queue.Empty:
                continue
            started = time.time()
            try:
                result = pipeline.run(
                    owner_id=owner,
                    max_events=self.budget_events,
                    consolidate=self.consolidate,
                )
                state = {
                    "owner_id": owner,
                    "status": result.get("status"),
                    "version": result.get("manifest", {}).get("output_version"),
                    "duration_ms": int((time.time() - started) * 1000),
                    "error": "",
                }
            except Exception as exc:  # 后台任务不能把主进程带崩
                state = {
                    "owner_id": owner,
                    "status": "failed",
                    "version": "",
                    "duration_ms": int((time.time() - started) * 1000),
                    "error": str(exc),
                }
            with self._lock:
                self._last = state
