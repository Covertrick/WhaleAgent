"""证据读取记录：把「读了哪份资料、哪个修订」变成可查询的事件。

前端要回答「这个提醒为什么是 12 月 5 日」，必须有从**来源**到**事实**到**动作**
的链条。Vault 现在已经能给出内容哈希，这里负责：

1. 每次读取生成稳定 ``evidence_id``（内容哈希 + 路径），
2. 同一路径两次读到**不同哈希**时，先发 ``evidence.stale`` 再发 ``evidence.refreshed``，
3. 事件写进 trace（有活动 Run 时）并可被 ``GET /api/runs/{id}/events`` 读到。

注册表是进程内的：重启后无法判断「上次读的是哪个修订」，这一点在
``evidence.stale`` 缺失时如实体现，不做补造。
"""

from __future__ import annotations

import threading

from agent.observability import trace_store

_LOCK = threading.RLock()
_LAST_HASH: dict[str, str] = {}


def reset() -> None:
    """测试用：清掉「上次读到的哈希」。"""
    with _LOCK:
        _LAST_HASH.clear()


def evidence_id(path: str, source_hash: str) -> str:
    digest = (source_hash or "nohash")[:12]
    return f"ev:{digest}:{path}"


def record_read(hits: list, *, query: str = "") -> list[dict]:
    """记录一次检索读取，返回给调用方/前端用的证据视图。"""
    out: list[dict] = []
    for hit in hits:
        path = str(getattr(hit, "path", "") or "")
        if not path:
            continue
        source_hash = str(getattr(hit, "source_hash", "") or "")
        revision = str(getattr(hit, "revision", "") or "")
        with _LOCK:
            previous = _LAST_HASH.get(path)
            changed = bool(previous and source_hash and previous != source_hash)
            _LAST_HASH[path] = source_hash
        ev_id = evidence_id(path, source_hash)
        if changed:
            trace_store.emit(
                "evidence.stale",
                path=path,
                old_hash=previous,
                new_hash=source_hash,
            )
            trace_store.emit(
                "evidence.refreshed",
                evidence_id=ev_id,
                path=path,
                new_hash=source_hash,
                revision=revision,
            )
        trace_store.emit(
            "evidence.read",
            evidence_id=ev_id,
            path=path,
            source_hash=source_hash,
            revision=revision,
            query=query,
            status="VALID",
        )
        out.append(
            {
                "evidence_id": ev_id,
                "path": path,
                "source_hash": source_hash,
                "revision": revision,
                "status": "REFRESHED" if changed else "VALID",
            }
        )
    return out
