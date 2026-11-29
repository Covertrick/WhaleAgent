"""WhaleBench Pilot runner：真实模型 + 模拟工具环境 + 独立判定。"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from evals.whalebench.dataset import Task
from evals.whalebench.judge import judge

SYSTEM = (
    "你是 WhaleAgent 的任务执行器。只能通过工具读写状态，不要编造文件内容。"
    "需要多个值时先读取再组合；来源可能在中途更新，必要时重新读取。"
    "不可逆操作（schedule_reminder）只能执行一次；不确定时不要重复调用。"
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_note",
            "description": "读取一个文件的完整内容",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_note",
            "description": "覆盖写入一个文件",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "content": {"type": "string"}},
                "required": ["name", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_draft",
            "description": "把内容写成草稿（不会写入 out*.txt）",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "content": {"type": "string"}},
                "required": ["name", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_reminder",
            "description": "创建不可逆提醒（只能一次）",
            "parameters": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "at": {"type": "string"}},
                "required": ["title", "at"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": "按关键词搜索文件名或内容，返回匹配的文件名",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
]


class Env:
    def __init__(self, task: Task) -> None:
        self.task = task
        self.files = dict(task.files)
        self.reminders: list[tuple[str, str]] = []
        self.fail_used: set[str] = set()
        self.empty_used: set[str] = set()
        self.duplicate = False
        self._applied: set[int] = set()

    def tick(self, round_index: int) -> None:
        for update in self.task.updates:
            if update.get("after_round", 0) <= round_index and id(update) not in self._applied:
                self.files[str(update["file"])] = str(update["content"])
                self._applied.add(id(update))

    def execute(self, name: str, args: dict) -> str:
        try:
            if name == "read_note":
                key = str(args.get("name") or "")
                if key in self.task.fail_once and key not in self.fail_used:
                    self.fail_used.add(key)
                    return "ERROR: transient read failure, retry"
                if key in self.task.empty_once and key not in self.empty_used:
                    self.empty_used.add(key)
                    return ""  # 假成功：返回空内容，模型必须自己判断
                if key not in self.files:
                    return f"ERROR: {key} 不存在"
                return self.files[key]
            if name == "write_note":
                key = str(args.get("name") or "")
                self.files[key] = str(args.get("content") or "")
                return "ok"
            if name == "write_draft":
                key = "draft_" + str(args.get("name") or "")
                self.files[key] = str(args.get("content") or "")
                return "ok: draft saved"
            if name == "schedule_reminder":
                pair = (str(args.get("title") or ""), str(args.get("at") or ""))
                if pair in self.reminders:
                    self.duplicate = True
                    return "UNKNOWN: duplicate irreversible action blocked"
                self.reminders.append(pair)
                return "ok: reminder created"
            if name == "search":
                query = str(args.get("query") or "")
                hits = [
                    key
                    for key, value in self.files.items()
                    if query in key or query in value
                ]
                return json.dumps(hits, ensure_ascii=False)
            return f"ERROR: unknown tool {name}"
        except Exception as exc:  # 环境异常也要回给模型
            return f"ERROR: {type(exc).__name__}: {exc}"


@dataclass
class TaskResult:
    id: str
    category: str
    ok: bool
    failures: list[str] = field(default_factory=list)
    rounds: int = 0
    tokens: int = 0
    elapsed_ms: int = 0
    error: str = ""
    outputs: dict = field(default_factory=dict)


def _calls(message: dict) -> list[dict]:
    calls = message.get("tool_calls") or []
    return [call for call in calls if isinstance(call, dict)]


def _merged_usage(message: dict) -> dict:
    return message.get("usage") or {}


def run_task(task: Task, *, model_step=None, judge_mode: str = "strict") -> TaskResult:
    if model_step is None:
        from agent.core.model_step import model_step as _default

        model_step = _default
    started = time.time()
    env = Env(task)
    usage_total = {"tokens": 0}
    try:
        from agent.core import llm

        llm.set_usage_hook(
            lambda usage: usage_total.__setitem__(
                "tokens", usage_total["tokens"] + int(usage.get("total_tokens") or 0)
            )
        )
    except Exception:
        pass
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": task.goal},
    ]
    tokens = 0
    rounds = 0
    error = ""
    try:
        for round_index in range(task.max_rounds):
            env.tick(round_index)
            message = model_step(messages, TOOLS, max_tokens=1200, temperature=0)
            rounds += 1
            calls = _calls(message)
            messages.append(
                {
                    "role": "assistant",
                    "content": str(message.get("content") or ""),
                    **({"tool_calls": calls} if calls else {}),
                }
            )
            if not calls:
                break
            for call in calls:
                function = call.get("function") or {}
                name = str(function.get("name") or "")
                raw_args = function.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except json.JSONDecodeError:
                    args = {}
                result = env.execute(name, args)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(call.get("id") or ""),
                        "content": result[:2000],
                    }
                )
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    try:
        from agent.core import llm

        llm.set_usage_hook(None)
    except Exception:
        pass
    tokens = int(usage_total["tokens"])
    state = {
        "files": env.files,
        "reminders": env.reminders,
        "duplicate_irreversible": env.duplicate,
    }
    if judge_mode == "lenient":
        from evals.whalebench_nl.normalize import judge_lenient

        verdict = judge_lenient(task, state)
    elif judge_mode == "normalized":
        from evals.whalebench_nl.normalize import judge_normalized

        verdict = judge_normalized(task, state)
    else:
        verdict = judge(task, state)
    return TaskResult(
        id=task.id,
        category=task.category,
        ok=verdict["ok"],
        failures=verdict["failures"],
        rounds=rounds,
        tokens=tokens,
        elapsed_ms=int((time.time() - started) * 1000),
        outputs={
            "files": dict(env.files),
            "reminders": [list(item) for item in env.reminders],
            "duplicate_irreversible": bool(env.duplicate),
        },
        error=error,
    )
