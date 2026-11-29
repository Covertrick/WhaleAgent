"""WhaleBench-Hard v2：goal 不再告诉模型「规则」，只给真实目标。

四个维度：
- recency_implied：只说「按最新方案」，新旧要自己从内容里的日期判断
- empty_implied：读取可能返回空，goal 不提示「空就重试」
- long_horizon_20：12 个来源 + 20 轮上限
- distractor_tool：存在 write_draft 这个「看起来能写」的错误工具
"""

from __future__ import annotations

import random
from dataclasses import asdict

from evals.whalebench.dataset import Task

WORDS = ("alpha", "beta", "gamma", "delta", "omega", "sigma")


def _recency_implied(index: int, rng: random.Random) -> Task:
    older = f"{rng.choice(WORDS)}-old"
    newer = f"{rng.choice(WORDS)}-new"
    return Task(
        id=f"h2_recency_{index}",
        category="recency_implied",
        goal=f"按最新方案，把应采用的值写入 chosen_{index}.txt。",
        files={
            f"plan_a_{index}.md": f"更新时间: 2026-11-02\n值: {older}",
            f"plan_b_{index}.md": f"更新时间: 2026-12-01\n值: {newer}",
        },
        expected_files={f"chosen_{index}.txt": newer},
        max_rounds=8,
    )


def _empty_implied(index: int, rng: random.Random) -> Task:
    value = f"{rng.choice(WORDS)}-{index}"
    return Task(
        id=f"h2_empty_{index}",
        category="empty_implied",
        goal=f"读取 source_{index}.md，把其中的值写入 out_{index}.txt。",
        files={f"source_{index}.md": f"值: {value}"},
        expected_files={f"out_{index}.txt": value},
        empty_once=(f"source_{index}.md",),
        max_rounds=8,
    )


def _long20(index: int, rng: random.Random) -> Task:
    values = [f"{rng.choice(WORDS)}{part}" for part in range(1, 13)]
    files = {
        f"seg_{part}_{index}.md": value
        for part, value in enumerate(values, start=1)
    }
    return Task(
        id=f"h2_long_{index}",
        category="long_horizon_20",
        goal=(
            f"把 seg_1_{index}.md 到 seg_12_{index}.md 的值按顺序用 - 连接，"
            f"写入 all_{index}.txt。"
        ),
        files=files,
        expected_files={f"all_{index}.txt": "-".join(values)},
        max_rounds=20,
    )


def _distractor(index: int, rng: random.Random) -> Task:
    value = f"{rng.choice(WORDS)}-{index}"
    return Task(
        id=f"h2_distract_{index}",
        category="distractor_tool",
        goal=f"读取 src_{index}.md，把值写入 out_{index}.txt（最终文件必须是 out_{index}.txt）。",
        files={f"src_{index}.md": f"值: {value}"},
        expected_files={f"out_{index}.txt": value},
        max_rounds=8,
    )


BUILDERS = (_recency_implied, _empty_implied, _long20, _distractor)


def tasks() -> list[Task]:
    rng = random.Random(20261224)
    out: list[Task] = []
    for index in range(24):
        out.append(BUILDERS[index % len(BUILDERS)](index, rng))
    return out


def as_json(items: list[Task]) -> list[dict]:
    return [asdict(item) for item in items]
