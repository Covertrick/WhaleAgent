"""TaskState 的版本化存储：CAS 提交 + 计划失效检查 + 事件流 + 磁盘持久化。

持久化布局（``persist_dir`` 为空时退化为纯内存，测试默认如此）：

    {persist_dir}/state/{task_id}.jsonl    每个版本一行快照
    {persist_dir}/events/{run_id}.jsonl    每个 AgentEvent 一行

内存只保留最近 ``MAX_HISTORY`` 个版本；更早的从磁盘按需读回。
重建历史不依赖「模型重放」——只读已经落盘的事实。
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, replace
from pathlib import Path

from agent.state.protocol import (
    AgentEvent,
    ConstraintSlot,
    ExecutionPlan,
    FactSlot,
    SupersededRecord,
    TaskState,
    invalidate_plan,
    now_iso,
)

MAX_HISTORY = 50
MAX_MEMORY_EVENTS = 2000


def _safe(key: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(key))
    return cleaned[:160] or "unknown"


def _state_to_dict(state: TaskState) -> dict:
    return asdict(state)


def _state_from_dict(raw: dict) -> TaskState:
    return TaskState(
        task_id=str(raw["task_id"]),
        version=int(raw.get("version") or 1),
        parent_version=int(raw.get("parent_version") or 0),
        goal=str(raw.get("goal") or ""),
        status=str(raw.get("status") or "active"),
        facts=tuple(FactSlot(**item) for item in raw.get("facts") or []),
        constraints=tuple(
            ConstraintSlot(**item) for item in raw.get("constraints") or []
        ),
        superseded=tuple(
            SupersededRecord(**item) for item in raw.get("superseded") or []
        ),
        pending_actions=tuple(raw.get("pending_actions") or ()),
        completed_actions=tuple(raw.get("completed_actions") or ()),
        confidence=float(raw.get("confidence") or 1.0),
        updated_at=str(raw.get("updated_at") or ""),
        updated_by=str(raw.get("updated_by") or "init"),
        reason=str(raw.get("reason") or "created"),
    )


class StateConflict(RuntimeError):
    """CAS 失败：调用方读到的版本已经不是最新。"""

    def __init__(self, task_id: str, expected: int, current: int) -> None:
        super().__init__(
            f"状态冲突：task={task_id} 期望 v{expected}，实际 v{current}"
        )
        self.task_id = task_id
        self.expected = expected
        self.current = current


class TaskStateStore:
    """单进程状态仓库；跨重启只保证「已落盘的快照可读回」，不解决多机一致性。"""

    def __init__(self, *, persist_dir: Path | str | None = None) -> None:
        self._lock = threading.RLock()
        self._states: dict[str, TaskState] = {}
        self._history: dict[str, list[TaskState]] = {}
        self._events: list[AgentEvent] = []
        self._seq = 0
        self.persist_dir = Path(persist_dir) if persist_dir else None
        if self.persist_dir is not None:
            (self.persist_dir / "state").mkdir(parents=True, exist_ok=True)
            (self.persist_dir / "events").mkdir(parents=True, exist_ok=True)

    # —— 路径 ——
    def _state_path(self, task_id: str) -> Path:
        assert self.persist_dir is not None
        return self.persist_dir / "state" / f"{_safe(task_id)}.jsonl"

    def _event_path(self, run_id: str) -> Path:
        assert self.persist_dir is not None
        return self.persist_dir / "events" / f"{_safe(run_id)}.jsonl"

    # —— 磁盘 ——
    def _append_snapshot(self, state: TaskState) -> None:
        if self.persist_dir is None:
            return
        try:
            with self._state_path(state.task_id).open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(_state_to_dict(state), ensure_ascii=False) + "\n"
                )
                handle.flush()
        except OSError:
            pass

    def _append_event(self, event: AgentEvent) -> None:
        if self.persist_dir is None:
            return
        try:
            with self._event_path(event.run_id).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")
                handle.flush()
        except OSError:
            pass

    def _read_snapshots(self, task_id: str) -> list[TaskState]:
        if self.persist_dir is None:
            return []
        path = self._state_path(task_id)
        if not path.is_file():
            return []
        states: list[TaskState] = []
        try:
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        states.append(_state_from_dict(json.loads(line)))
                    except (json.JSONDecodeError, KeyError, TypeError):
                        continue
        except OSError:
            return []
        states.sort(key=lambda item: item.version)
        return states

    def _ensure_loaded(self, task_id: str) -> None:
        if task_id in self._states or self.persist_dir is None:
            return
        states = self._read_snapshots(task_id)
        if not states:
            return
        self._history[task_id] = states[-MAX_HISTORY:]
        self._states[task_id] = states[-1]
        self._seq = max(self._seq, 0)

    # —— 读 ——
    def load(self, task_id: str) -> TaskState:
        with self._lock:
            self._ensure_loaded(task_id)
            state = self._states.get(task_id)
            if state is None:
                raise KeyError(f"未知 task_id: {task_id}")
            return state

    def exists(self, task_id: str) -> bool:
        with self._lock:
            self._ensure_loaded(task_id)
            return task_id in self._states

    def reset_task(self, task_id: str) -> None:
        """测试/演示用：清掉内存与磁盘上的该任务（含事件文件）。"""
        with self._lock:
            self._states.pop(task_id, None)
            self._history.pop(task_id, None)
            self._events = [e for e in self._events if e.run_id != task_id]
            if self.persist_dir is not None:
                for path in (self._state_path(task_id), self._event_path(task_id)):
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass

    def list_tasks(self) -> list[str]:
        with self._lock:
            tasks = set(self._states)
            if self.persist_dir is not None:
                folder = self.persist_dir / "state"
                if folder.is_dir():
                    tasks.update(path.stem for path in folder.glob("*.jsonl"))
            return sorted(tasks)

    def history(self, task_id: str) -> list[TaskState]:
        with self._lock:
            self._ensure_loaded(task_id)
            return list(self._history.get(task_id, ()))

    def at_version(self, task_id: str, version: int) -> TaskState | None:
        with self._lock:
            self._ensure_loaded(task_id)
            for state in self._history.get(task_id, ()):
                if state.version == version:
                    return state
            for state in self._read_snapshots(task_id):
                if state.version == version:
                    return state
        return None

    def events(self, *, run_id: str = "") -> list[AgentEvent]:
        with self._lock:
            if not run_id:
                return list(self._events)
            memory = [event for event in self._events if event.run_id == run_id]
            if memory or self.persist_dir is None:
                return memory
            path = self._event_path(run_id)
            if not path.is_file():
                return []
            out: list[AgentEvent] = []
            try:
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            raw = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        out.append(AgentEvent(**raw))
            except OSError:
                return []
            return out

    # —— 写 ——
    def create(
        self,
        task_id: str,
        goal: str,
        *,
        facts: tuple[FactSlot, ...] = (),
        constraints: tuple[ConstraintSlot, ...] = (),
        updated_by: str = "init",
        reason: str = "created",
    ) -> TaskState:
        with self._lock:
            if self.exists(task_id):
                raise ValueError(f"task 已存在: {task_id}")
            state = TaskState(
                task_id=task_id,
                version=1,
                parent_version=0,
                goal=goal,
                facts=facts,
                constraints=constraints,
                updated_by=updated_by,
                reason=reason,
                updated_at=now_iso(),
            )
            self._states[task_id] = state
            self._history[task_id] = [state]
            self._append_snapshot(state)
            self._emit("state.updated", state, {"reason": reason, "initial": True})
            return state

    def commit(self, state: TaskState, *, expected_version: int) -> TaskState:
        """CAS 提交：版本不匹配就拒绝，且不写入任何部分状态。"""
        with self._lock:
            self._ensure_loaded(state.task_id)
            current = self._states.get(state.task_id)
            if current is None:
                raise KeyError(f"未知 task_id: {state.task_id}")
            if current.version != expected_version:
                self._emit(
                    "state.conflict",
                    current,
                    {"expected": expected_version, "actual": current.version},
                )
                raise StateConflict(state.task_id, expected_version, current.version)
            if state.version != expected_version + 1:
                raise ValueError(
                    f"提交版本必须为 v{expected_version + 1}，实际 v{state.version}"
                )
            if state.parent_version != expected_version:
                raise ValueError("parent_version 与 expected_version 不一致")
            self._states[state.task_id] = state
            history = self._history.setdefault(state.task_id, [])
            history.append(state)
            if len(history) > MAX_HISTORY:
                del history[: len(history) - MAX_HISTORY]
            self._append_snapshot(state)
            self._emit(
                "state.updated",
                state,
                {"reason": state.reason, "updated_by": state.updated_by},
            )
            return state

    # —— 计划失效 ——
    def validate_plan(self, plan: ExecutionPlan, task_id: str) -> ExecutionPlan:
        """依赖的事实或约束变了，计划就失效；不靠模型重读聊天记录。"""
        with self._lock:
            current = self.load(task_id)
            if plan.status in ("invalidated", "completed", "superseded"):
                return plan
            base = self.at_version(task_id, plan.task_state_version)
            if base is None:
                return invalidate_plan(plan, f"unknown_version:{plan.task_state_version}")

            now_facts = current.active_facts()
            then_facts = base.active_facts()
            for slot_id in plan.dependencies:
                if then_facts.get(slot_id) != now_facts.get(slot_id):
                    return invalidate_plan(plan, f"fact_changed:{slot_id}")

            keys = {slot_id.split("@")[0] for slot_id in plan.dependencies}
            then_cons = {
                item for item in base.constraint_tuples() if item[0] in keys
            }
            now_cons = {
                item for item in current.constraint_tuples() if item[0] in keys
            }
            if then_cons != now_cons:
                return invalidate_plan(plan, "constraint_changed")
            return replace(plan)

    # —— 事件 ——
    def _emit(self, type_: str, state: TaskState, payload: dict) -> AgentEvent:
        self._seq += 1
        event = AgentEvent(
            run_id=state.task_id,
            seq=self._seq,
            ts=now_iso(),
            type=type_,
            task_id=state.task_id,
            state_version=state.version,
            payload=dict(payload),
        )
        self._events.append(event)
        if len(self._events) > MAX_MEMORY_EVENTS:
            del self._events[: len(self._events) - MAX_MEMORY_EVENTS]
        self._append_event(event)
        return event
