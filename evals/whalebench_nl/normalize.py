"""归一化诊断判定：只用于口径对比，不替代官方严格判定。

规则有限且写死：
- 去掉行首标签（数据库/方案/联系方式/值/更新/来源 + 冒号）；
- 去掉行尾「（来源: ...）」注记；
- 取第一行非空内容比较。
"""

from __future__ import annotations

import re

LABEL = re.compile(r"^\s*(数据库|方案|联系方式|负责人联系方式|值|更新|来源|上线|时间)\s*[:：]\s*")
SOURCE = re.compile(r"[（(]\s*来源\s*[:：].*?[)）]\s*$")


def normalize(text: str) -> str:
    for line in str(text or "").splitlines():
        item = LABEL.sub("", line.strip())
        item = SOURCE.sub("", item).strip()
        if item:
            return item
    return ""


def judge_lenient(task, state: dict) -> dict:
    """仅诊断：期望值出现在实际内容中即算「选对值」，不管标签/注记。"""
    failures: list[str] = []
    files = state.get("files") or {}
    for name, expected in task.expected_files.items():
        actual = str(files.get(name) or "")
        if normalize(str(expected)) not in actual:
            failures.append(f"file:{name} expected={expected!r} actual={actual!r}")
    actual_reminders = sorted(tuple(item) for item in (state.get("reminders") or []))
    if actual_reminders != sorted(task.expected_reminders):
        failures.append(f"reminders expected={task.expected_reminders!r} actual={actual_reminders!r}")
    return {"ok": not failures, "failures": failures}


def judge_normalized(task, state: dict) -> dict:
    failures: list[str] = []
    files = state.get("files") or {}
    for name, expected in task.expected_files.items():
        actual = str(files.get(name) or "")
        if normalize(actual) != normalize(str(expected)):
            failures.append(f"file:{name} expected={expected!r} actual={actual!r}")
    actual_reminders = sorted(tuple(item) for item in (state.get("reminders") or []))
    if actual_reminders != sorted(task.expected_reminders):
        failures.append(f"reminders expected={task.expected_reminders!r} actual={actual_reminders!r}")
    return {"ok": not failures, "failures": failures}
