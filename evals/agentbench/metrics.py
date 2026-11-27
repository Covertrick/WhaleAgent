"""AgentBench 指标。

全部按「最终状态」打分，不看自然语言表述：

- fact_accuracy      期望事实（key@scope）是否全部正确
- constraint_satisfaction  期望约束（key,value,polarity）是否都在
- conflict_resolution 已作废的旧值是否没有再出现
- memory_precision   返回的事实里有多少是对的（惩罚乱塞）
- task_completion    事实对 + 约束齐 + 无陈旧值
- context_tokens     该策略会塞进上下文的 token 量
"""

from __future__ import annotations

from typing import Any


def score_task(task: dict, answer: dict[str, Any]) -> dict[str, Any]:
    expected = task["expected"]
    want_facts: dict[str, str] = expected["facts"]
    got_facts: dict[str, str] = answer.get("facts") or {}

    hit = sum(1 for key, value in want_facts.items() if got_facts.get(key) == value)
    extra = sum(1 for key, value in got_facts.items() if want_facts.get(key) != value)

    want_constraints = {tuple(item) for item in expected["constraints"]}
    got_constraints = {tuple(item) for item in (answer.get("constraints") or [])}
    constraint_hits = len(want_constraints & got_constraints)

    stale_values = list(expected.get("stale_values") or [])
    # 旧值如果在新状态里以另一个作用域合法出现（生产/测试分家），不算泄漏
    legacy_still_valid = set(want_facts.values())
    stale_leaked = sum(
        1
        for value in stale_values
        if value in got_facts.values() and value not in legacy_still_valid
    )

    fact_accuracy = hit / len(want_facts) if want_facts else 1.0
    constraint_satisfaction = (
        constraint_hits / len(want_constraints) if want_constraints else 1.0
    )
    memory_precision = hit / (hit + extra) if (hit + extra) else 1.0
    conflict_ok = 1.0 if (not stale_values or stale_leaked == 0) else 0.0
    completion = 1.0 if (
        fact_accuracy == 1.0 and constraint_satisfaction == 1.0 and conflict_ok == 1.0
    ) else 0.0

    return {
        "fact_accuracy": round(fact_accuracy, 4),
        "constraint_satisfaction": round(constraint_satisfaction, 4),
        "memory_precision": round(memory_precision, 4),
        "conflict_resolution": conflict_ok,
        "task_completion": completion,
        "context_tokens": int(answer.get("context_tokens") or 0),
        "stale_leaked": stale_leaked,
    }


def aggregate(rows: list[dict]) -> dict[str, Any]:
    keys = (
        "fact_accuracy",
        "constraint_satisfaction",
        "memory_precision",
        "conflict_resolution",
        "task_completion",
    )
    if not rows:
        return {key: 0.0 for key in keys} | {"context_tokens": 0, "tasks": 0}
    out: dict[str, Any] = {
        key: round(sum(row[key] for row in rows) / len(rows), 4) for key in keys
    }
    out["context_tokens"] = int(
        round(sum(row["context_tokens"] for row in rows) / len(rows))
    )
    out["tasks"] = len(rows)
    return out
