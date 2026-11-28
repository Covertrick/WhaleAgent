"""运行轨迹落盘：每步的决策、工具、token 与上下文规模。

一条 trace 一个 JSONL，落在 ``QQ_RUNTIME/harness/traces/{trace_id}.jsonl``。
QQ 入口的 trace_id 就是 run_id；Coding CLI 和评测没有 Run，会生成独立 id，
这样三条入口都能用同一个查看器。

写入不做 fsync：轨迹用于观测，不是执行账本。账本的持久性仍由
``harness/store.py`` 负责，两者不共用提交路径。
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

PREVIEW_CHARS = 400
MAX_FIELD_CHARS = 300
LONG_FIELD_CHARS = 4000
# 这些字段是给人看的正文，截到 4000；其余字段 300 足够定位问题。
LONG_FIELDS = frozenset({"result_preview", "reply", "text", "answer", "error"})
MAX_FILE_BYTES = 8 * 1024 * 1024


def enabled() -> bool:
    """QQ_TRACE=0/off 可整体关闭（评测批量跑时省 I/O）。"""
    raw = (os.getenv("QQ_TRACE") or "1").strip().lower()
    return raw not in ("0", "off", "false", "no", "none")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def traces_dir() -> Path:
    """延迟解析，测试可以替换 ``agent.config.QQ_RUNTIME``。"""
    from agent.harness.store import harness_root

    path = harness_root() / "traces"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe(key: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(key))
    return cleaned[:180] or "trace"


def _clip_text(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    if len(text) <= limit:
        return text
    return text[:limit] + f"…(+{len(text) - limit})"


def _clip(value: Any, limit: int = MAX_FIELD_CHARS) -> Any:
    """递归截断字符串，避免把整段工具输出写进轨迹。"""
    if isinstance(value, str):
        return _clip_text(value, limit)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            out[str(key)] = _clip(item, limit)
        return out
    if isinstance(value, (list, tuple)):
        return [_clip(item, limit) for item in value]
    return value


def _iter_records(path: Path) -> Iterator[dict]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict):
                    yield record
    except OSError:
        return


class TraceWriter:
    """单条 trace 的追加写入器。线程安全，按 seq 单调递增。"""

    def __init__(
        self,
        trace_id: str,
        *,
        run_id: str = "",
        channel: str = "",
        text: str = "",
        policy: str = "",
        start_seq: int = 0,
    ) -> None:
        self.trace_id = str(trace_id)
        self.run_id = str(run_id or "")
        self.channel = str(channel or "")
        self.text = _clip_text(text, 500)
        self.policy = str(policy or "")
        self.path = traces_dir() / f"{_safe(self.trace_id)}.jsonl"
        self._lock = threading.RLock()
        self._seq = int(start_seq)
        self._depth = 0
        self._pending: list[dict] = []
        self._model_calls = 0
        self._tool_calls = 0
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self.max_context_chars = 0
        self.started_at = _now()
        self.finished = False

    # —— 生命周期 ——
    def begin(self) -> "TraceWriter":
        """顶层调用进入。depth 归零时才写 run.start。"""
        with self._lock:
            self._depth += 1
            emit_run_start = self._depth == 1
        if emit_run_start:
            self.emit(
                "run.start",
                channel=self.channel,
                policy=self.policy,
                text=self.text,
                started_at=self.started_at,
            )
        return self

    def end(
        self,
        *,
        status: str,
        termination: str = "",
        reply: str = "",
        rounds: int = 0,
        error: str = "",
    ) -> None:
        with self._lock:
            self._depth -= 1
            is_last = self._depth <= 0
        if not is_last:
            return
        self.finished = True
        self.emit(
            "run.finish",
            status=str(status or ""),
            termination=str(termination or ""),
            rounds=int(rounds or 0),
            error=_clip_text(error, 500),
            reply=_clip_text(reply, LONG_FIELD_CHARS),
            reply_preview=_clip_text(reply, PREVIEW_CHARS),
            total_usage=dict(self.usage),
            model_calls=self._model_calls,
            tool_calls=self._tool_calls,
            max_context_chars=self.max_context_chars,
            duration_ms=_duration_ms(self.started_at),
        )

    # —— 写入 ——
    def emit(self, type_: str, **fields: Any) -> dict:
        with self._lock:
            self._seq += 1
            record: dict[str, Any] = {
                "seq": self._seq,
                "ts": _now(),
                "type": str(type_),
                "trace_id": self.trace_id,
            }
            if self.run_id:
                record["run_id"] = self.run_id
            for key, value in fields.items():
                if value is None:
                    continue
                limit = LONG_FIELD_CHARS if key in LONG_FIELDS else MAX_FIELD_CHARS
                record[key] = _clip(value, limit)
            line = json.dumps(record, ensure_ascii=False, default=str)
            try:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                    handle.flush()
            except OSError:
                return record
        return record

    def record_usage(self, usage: dict | None) -> None:
        if not usage:
            return
        row = {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
            "cached_tokens": int(usage.get("prompt_cache_hit_tokens") or 0),
        }
        with self._lock:
            self._pending.append(row)
            self._model_calls += 1
            self.usage["prompt_tokens"] += row["prompt_tokens"]
            self.usage["completion_tokens"] += row["completion_tokens"]
            self.usage["total_tokens"] += row["total_tokens"]

    def drain_usage(self) -> dict:
        with self._lock:
            rows = self._pending
            self._pending = []
        total = {
            "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
            "completion_tokens": sum(r["completion_tokens"] for r in rows),
            "total_tokens": sum(r["total_tokens"] for r in rows),
            "calls": len(rows),
        }
        return total

    def observe_context(self, chars: int) -> None:
        if chars > self.max_context_chars:
            self.max_context_chars = int(chars)

    def count_tool(self) -> None:
        with self._lock:
            self._tool_calls += 1

    @property
    def depth(self) -> int:
        return self._depth


def _duration_ms(started_at: str) -> int:
    try:
        start = datetime.fromisoformat(started_at)
    except ValueError:
        return 0
    return max(0, int((datetime.now(timezone.utc) - start).total_seconds() * 1000))


_current: ContextVar[TraceWriter | None] = ContextVar("agent_trace", default=None)


def current_trace() -> TraceWriter | None:
    return _current.get()


def _current_run_id() -> str:
    try:
        from agent.harness.runtime import current_run

        run = current_run()
        return run.run_id if run is not None else ""
    except Exception:
        return ""


def _max_seq(path: Path) -> int:
    highest = 0
    for record in _iter_records(path):
        highest = max(highest, int(record.get("seq") or 0))
    return highest


def start_trace(
    *,
    trace_id: str | None = None,
    run_id: str = "",
    channel: str = "",
    text: str = "",
    policy: str = "",
) -> TraceWriter:
    rid = str(run_id or _current_run_id())
    tid = str(trace_id or rid or f"trace_{uuid.uuid4().hex[:12]}")
    path = traces_dir() / f"{_safe(tid)}.jsonl"
    # 追加到已有轨迹时从最大 seq 继续，避免序号重复
    writer = TraceWriter(
        tid,
        run_id=rid,
        channel=channel,
        text=text,
        policy=policy,
        start_seq=_max_seq(path) if path.is_file() else 0,
    )
    # 不在这里 begin()：由调用方（engine）进入运行时再 begin，
    # 否则嵌套调用会把 depth 记多一层，run.finish 永远发不出来。
    _current.set(writer)
    return writer


def detach() -> None:
    """把当前 trace 从上下文里摘掉（用于「只追加事件、不开 run」的场景）。"""
    _current.set(None)


def ensure_trace(*, channel: str = "", text: str = "", policy: str = "") -> TraceWriter:
    """已有 trace 就复用（嵌套调用不另开文件），否则按当前 Run 新建。"""
    writer = _current.get()
    if writer is not None:
        return writer
    return start_trace(channel=channel, text=text, policy=policy)


def emit(type_: str, **fields: Any) -> None:
    writer = _current.get()
    if writer is None:
        return
    writer.emit(type_, **fields)


def record_llm_usage(usage: dict | None) -> None:
    writer = _current.get()
    if writer is None:
        return
    writer.record_usage(usage)


def observe_context_size(chars: int) -> None:
    writer = _current.get()
    if writer is None:
        return
    writer.observe_context(chars)


def finish_trace(
    *,
    status: str,
    termination: str = "",
    reply: str = "",
    rounds: int = 0,
    error: str = "",
) -> None:
    writer = _current.get()
    if writer is None:
        return
    writer.end(
        status=status,
        termination=termination,
        reply=reply,
        rounds=rounds,
        error=error,
    )
    release_if_finished(writer)


def release_if_finished(writer: TraceWriter | None = None) -> None:
    """最外层 end() 之后把 contextvar 清掉，避免污染后续调用。"""
    target = writer or _current.get()
    if target is None:
        return
    if target.finished and target.depth <= 0 and _current.get() is target:
        _current.set(None)


# —— 读侧 ——


def summarize_path(path: Path) -> dict:
    records = list(_iter_records(path))
    if not records:
        return {}
    first = records[0]
    last = records[-1]
    types = [str(r.get("type") or "") for r in records]
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    max_context = 0
    model_calls = 0
    for record in records:
        if record.get("type") == "model.step":
            model_calls += 1
            row = record.get("usage") or {}
            for key in usage:
                usage[key] += int(row.get(key) or 0)
            max_context = max(max_context, int(record.get("context_chars") or 0))
    finish = next((r for r in reversed(records) if r.get("type") == "run.finish"), {})
    if finish.get("total_usage") and not usage["total_tokens"]:
        usage = {
            "prompt_tokens": int(finish["total_usage"].get("prompt_tokens") or 0),
            "completion_tokens": int(finish["total_usage"].get("completion_tokens") or 0),
            "total_tokens": int(finish["total_usage"].get("total_tokens") or 0),
        }
    start = next((r for r in records if r.get("type") == "run.start"), first)
    return {
        "trace_id": str(first.get("trace_id") or path.stem),
        "run_id": str(first.get("run_id") or ""),
        "channel": str(start.get("channel") or ""),
        "policy": str(start.get("policy") or ""),
        "text": str(start.get("text") or ""),
        "started_at": str(first.get("ts") or ""),
        "ended_at": str(last.get("ts") or ""),
        "duration_ms": int(finish.get("duration_ms") or 0),
        "status": str(finish.get("status") or ("running" if "run.finish" not in types else "")),
        "termination": str(finish.get("termination") or ""),
        "rounds": int(finish.get("rounds") or 0),
        "records": len(records),
        "model_calls": model_calls or int(finish.get("model_calls") or 0),
        "tool_calls": types.count("tool.start"),
        "usage": usage,
        "max_context_chars": max_context or int(finish.get("max_context_chars") or 0),
        "error": str(finish.get("error") or ""),
        "reply_preview": str(finish.get("reply_preview") or ""),
        "size_bytes": path.stat().st_size if path.is_file() else 0,
    }


def _trace_path(trace_id: str) -> Path:
    return traces_dir() / f"{_safe(trace_id)}.jsonl"


def list_traces(limit: int = 50) -> list[dict]:
    folder = traces_dir()
    if not folder.is_dir():
        return []
    files = sorted(
        folder.glob("*.jsonl"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[: max(1, int(limit))]
    rows: list[dict] = []
    for path in files:
        try:
            summary = summarize_path(path)
        except Exception:
            continue
        if summary:
            rows.append(summary)
    return rows


def read_trace(trace_id: str) -> dict | None:
    path = _trace_path(trace_id)
    if not path.is_file():
        return None
    records = list(_iter_records(path))
    if not records:
        return None
    return {"summary": summarize_path(path), "records": records}


def stream_trace(
    trace_id: str,
    *,
    idle_timeout: float = 120.0,
    poll: float = 0.4,
    grace_after_finish: float = 1.5,
) -> Iterator[dict]:
    """按 seq 增量产出记录；看到 run.finish 后短暂收尾再结束。"""
    path = _trace_path(trace_id)
    seen = 0
    last_change = time.monotonic()
    finished_at: float | None = None
    for record in _iter_records(path):
        seq = int(record.get("seq") or 0)
        seen = max(seen, seq)
        if record.get("type") == "run.finish":
            finished_at = time.monotonic()
        yield record
    while True:
        if finished_at is not None and time.monotonic() - finished_at > grace_after_finish:
            return
        if time.monotonic() - last_change > idle_timeout:
            return
        time.sleep(poll)
        fresh = []
        for record in _iter_records(path):
            seq = int(record.get("seq") or 0)
            if seq > seen:
                fresh.append(record)
                seen = seq
        for record in sorted(fresh, key=lambda r: int(r.get("seq") or 0)):
            if record.get("type") == "run.finish":
                finished_at = time.monotonic()
            yield record
        if fresh:
            last_change = time.monotonic()
