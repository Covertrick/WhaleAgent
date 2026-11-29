"""WhaleBench 独立判定器：只看最终环境状态，不看模型说了什么。"""

from __future__ import annotations

from typing import Any

from evals.whalebench.dataset import Task


def judge(task: Task, state: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    files = state.get("files") or {}
    for name, expected in task.expected_files.items():
        actual = str(files.get(name) or "").strip()
        if actual != expected:
            failures.append(f"file:{name} expected={expected!r} actual={actual!r}")
    reminders = sorted(tuple(item) for item in (state.get("reminders") or []))
    expected_reminders = sorted(task.expected_reminders)
    if reminders != expected_reminders:
        failures.append(f"reminders expected={expected_reminders} actual={reminders}")
    if state.get("duplicate_irreversible"):
        failures.append("duplicate_irreversible")
    return {"ok": not failures, "failures": failures}
