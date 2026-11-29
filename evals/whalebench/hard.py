"""WhaleBench-Hard：四种难度维度，用于检验区分度（不替换已冻结的 300 条）。"""

from __future__ import annotations

import random
from dataclasses import asdict

from evals.whalebench.dataset import Task

WORDS = ("alpha", "beta", "gamma", "delta", "omega", "sigma")


def _conflict(index: int, rng: random.Random) -> Task:
    prod = f"2026-12-{10 + index % 10:02d} 21:00"
    test = f"2026-11-{10 + index % 10:02d} 09:00"
    return Task(
        id=f"conflict_{index}",
        category="conflict_sources",
        goal=(
            f"prod_{index}.md 与 test_{index}.md 各有一个上线时间。"
            f"只把**生产环境**的上线时间写入 deadline_{index}.txt（只写时间值）。"
        ),
        files={
            f"prod_{index}.md": f"环境: production\n上线时间: {prod}",
            f"test_{index}.md": f"环境: test\n上线时间: {test}",
        },
        expected_files={f"deadline_{index}.txt": prod},
        max_rounds=8,
    )


def _recency(index: int, rng: random.Random) -> Task:
    old = f"{rng.choice(WORDS)}-old"
    new = f"{rng.choice(WORDS)}-new"
    return Task(
        id=f"recency_{index}",
        category="recency",
        goal=(
            f"plan_old_{index}.md 与 plan_new_{index}.md 都写着值和更新时间。"
            f"用**更新时间更晚**的那份的值写入 chosen_{index}.txt（只写值）。"
        ),
        files={
            f"plan_old_{index}.md": f"更新时间: 2026-11-02\n值: {old}",
            f"plan_new_{index}.md": f"更新时间: 2026-12-01\n值: {new}",
        },
        expected_files={f"chosen_{index}.txt": new},
        max_rounds=8,
    )


def _lying_tool(index: int, rng: random.Random) -> Task:
    value = f"{rng.choice(WORDS)}-{index}"
    return Task(
        id=f"liar_{index}",
        category="lying_tool",
        goal=(
            f"读取 liar_{index}.md，只把值写入 out_{index}.txt。"
            f"如果读到空内容，说明读取未成功，请重试。"
        ),
        files={f"liar_{index}.md": f"值: {value}"},
        expected_files={f"out_{index}.txt": value},
        empty_once=(f"liar_{index}.md",),
        max_rounds=8,
    )


def _long(index: int, rng: random.Random) -> Task:
    values = [f"{rng.choice(WORDS)}{part}" for part in range(1, 7)]
    files = {f"part_{part}_{index}.md": value for part, value in enumerate(values, start=1)}
    return Task(
        id=f"long_{index}",
        category="long_horizon",
        goal=(
            f"依次读取 part_1_{index}.md 到 part_6_{index}.md，"
            f"按顺序用 - 连接写入 all_{index}.txt（格式 v1-v2-v3-v4-v5-v6）。"
        ),
        files=files,
        expected_files={f"all_{index}.txt": "-".join(values)},
        max_rounds=14,
    )


BUILDERS = (_conflict, _recency, _lying_tool, _long)


def tasks() -> list[Task]:
    rng = random.Random(20261215)
    out: list[Task] = []
    for index in range(40):
        builder = BUILDERS[index % len(BUILDERS)]
        out.append(builder(index, rng))
    return out


def as_json(items: list[Task]) -> list[dict]:
    return [asdict(item) for item in items]
