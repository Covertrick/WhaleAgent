"""SSE 事件流（与 FastAPI 解耦，便于单测）。

服务端序号来自 ``TaskStateStore`` 的 ``event.seq``；``after`` 来自
``Last-Event-ID`` 或 ``?after=``。先发一份合并快照，再按 seq 推增量。
"""

from __future__ import annotations

import time
from typing import Any, Callable, Iterable, Iterator


def iter_event_stream(
    store: Any,
    *,
    task_id: str,
    run_id: str,
    after: int = 0,
    idle_limit: int = 60,
    poll_sleep: float = 1.0,
    fetch: Callable[[str, Any], list] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> Iterator[dict]:
    if fetch is None:
        from agent.state.query import run_events

        fetch = run_events
    sleep = sleep or time.sleep

    yield {"kind": "snapshot", "events": fetch(run_id, store)}

    seen = int(after)
    idle = 0
    while idle < max(1, int(idle_limit)):
        fresh = [event for event in store.events(run_id=task_id) if event.seq > seen]
        for event in fresh:
            if int(event.seq) <= seen:
                continue
            seen = int(event.seq)
            yield {
                "kind": "event",
                "id": int(event.seq),
                "type": event.type,
                "ts": event.ts,
                "state_version": event.state_version,
                "payload": event.payload,
            }
        if fresh:
            idle = 0
        else:
            idle += 1
            sleep(poll_sleep)
    yield {"kind": "done"}
