"""Dreaming Memory：L0 Transcripts + L1 Notes（S1/S2，影子模式）。

- 只新增表，不改旧 memory.py / knowledge/store.py；
- `QQ_MEMORY_DREAMING=0` 默认关，写入不接管现有读写；
- 没有来源的笔记只能是 CANDIDATE + source_incomplete，永不自动晋升。
"""

from __future__ import annotations

import os


def enabled() -> bool:
    raw = (os.getenv("QQ_MEMORY_DREAMING") or "0").strip().lower()
    return raw in ("1", "on", "true", "yes")


from agent.memory.dreaming.notes import NoteStore  # noqa: E402
from agent.memory.dreaming.transcripts import TranscriptStore  # noqa: E402

__all__ = ["NoteStore", "TranscriptStore", "enabled"]
