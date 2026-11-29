"""跨重启的不可逆工具封禁集合。

RoutingExecutor 需要一个 set 接口；这里用子类实现，add 时落盘，
新进程启动后仍然知道「这个任务里某个不可逆动作结果未知，不许重放」。
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

LOG = logging.getLogger("whaleagent.blocked")


class PersistentBlockedSet(set):
    def __init__(self, path: Path | str, key: str) -> None:
        self._path = Path(path)
        self._key = str(key)
        data = self._load()
        initial = data.get(self._key) or []
        super().__init__(str(item) for item in initial if item)

    def _load(self) -> dict:
        if not self._path.is_file():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def add(self, item: str) -> None:
        if item in self:
            return
        super().add(item)
        self._flush()

    def discard(self, item: str) -> None:
        if item not in self:
            return
        super().discard(item)
        self._flush()

    def _flush(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        data = self._load()
        data[self._key] = sorted(self)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self._path)
        except OSError as exc:
            LOG.error("封禁集合落盘失败 key=%s: %s", self._key, exc)
