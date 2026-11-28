"""SSE 事件流：快照、序号过滤、Last-Event-ID 续传、空闲结束。"""

from __future__ import annotations

import unittest
from dataclasses import dataclass

from agent.state.stream import iter_event_stream


@dataclass
class FakeEvent:
    seq: int
    type: str = "state.updated"
    ts: str = "2026-01-01T00:00:00+00:00"
    state_version: int = 1
    payload: dict | None = None


class FakeStore:
    def __init__(self, events: list[FakeEvent]) -> None:
        self._events = events

    def events(self, *, run_id: str = "") -> list[FakeEvent]:
        return list(self._events)


class StreamTests(unittest.TestCase):
    def _stream(self, events, *, after=0, idle_limit=1):
        return list(
            iter_event_stream(
                FakeStore(events),
                task_id="t",
                run_id="r",
                after=after,
                idle_limit=idle_limit,
                fetch=lambda run_id, store: [{"type": "run.start"}],
                sleep=lambda _s: None,
            )
        )

    def test_snapshot_first(self) -> None:
        items = self._stream([])
        self.assertEqual(items[0]["kind"], "snapshot")
        self.assertEqual(items[0]["events"][0]["type"], "run.start")
        self.assertEqual(items[-1]["kind"], "done")

    def test_after_filters_old_events(self) -> None:
        events = [FakeEvent(1), FakeEvent(2), FakeEvent(3)]
        items = self._stream(events, after=1)
        ids = [item["id"] for item in items if item["kind"] == "event"]
        self.assertEqual(ids, [2, 3])

    def test_no_duplicates_within_stream(self) -> None:
        items = self._stream([FakeEvent(1), FakeEvent(1), FakeEvent(2)], after=0)
        ids = [item["id"] for item in items if item["kind"] == "event"]
        self.assertEqual(ids, [1, 2])

    def test_empty_stream_terminates(self) -> None:
        items = self._stream([], idle_limit=2)
        self.assertEqual([i["kind"] for i in items], ["snapshot", "done"])


if __name__ == "__main__":
    unittest.main()
