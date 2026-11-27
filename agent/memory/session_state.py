"""按会话维护 TaskStateEngine。

每个会话（QQ 私聊/群、网页 tab）挂一个状态机：用户每说一句就 ingest，
组装 system 时把「当前有效事实 + 不可违反约束」渲染进去。这样多轮里的
改口、作用域拆分、作废信息不会靠模型自己记。

``QQ_STATE_MEMORY=0`` 可整体关掉，回到纯 RAG 记忆。
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict

from agent.memory.state_engine import IngestResult, TaskStateEngine

MAX_SESSIONS = 256

_LOCK = threading.RLock()
_ENGINES: "OrderedDict[str, TaskStateEngine]" = OrderedDict()


def enabled() -> bool:
    raw = (os.getenv("QQ_STATE_MEMORY") or "1").strip().lower()
    return raw not in ("0", "off", "false", "no", "none")


def engine_for(session_key: str) -> TaskStateEngine:
    key = str(session_key or "anon")
    with _LOCK:
        engine = _ENGINES.get(key)
        if engine is None:
            engine = TaskStateEngine()
            _ENGINES[key] = engine
            while len(_ENGINES) > MAX_SESSIONS:
                _ENGINES.popitem(last=False)
        else:
            _ENGINES.move_to_end(key)
        return engine


def ingest(session_key: str, text: str) -> IngestResult:
    if not enabled():
        return IngestResult()
    return engine_for(session_key).ingest(text or "")


def render_block(session_key: str, *, budget_tokens: int = 400) -> str:
    if not enabled():
        return ""
    rendered = engine_for(session_key).render(budget_tokens=budget_tokens)
    if not rendered.strip():
        return ""
    return "当前任务状态（由状态机维护；与历史冲突时以此为准）：\n" + rendered


def reset(session_key: str) -> None:
    with _LOCK:
        _ENGINES.pop(str(session_key or "anon"), None)


def clear_all() -> None:
    with _LOCK:
        _ENGINES.clear()
