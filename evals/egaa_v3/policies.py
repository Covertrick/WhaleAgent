"""四组策略的离线模拟：只用于 Phase C 的方向性对照，不代表真实模型行为。

- react：逐个读、拿最后读到的值写目标（不会组合）。
- egaa_v2：计划期绑定单个 value_from；写入后来源变化不修复。
- v3_no_repair：执行期组合（多证据），但不处理写入后的变化。
- v3_full：执行期组合 + 写入后变化触发局部修复（只重写目标）。
"""

from __future__ import annotations

from typing import Any

from evals.egaa_v3.dataset import Task


def _result(store: dict[str, str], *, stale: set[str], repairs: int, replans: int, steps: int) -> dict[str, Any]:
    return {
        "store": dict(store),
        "stale": sorted(stale),
        "repairs": repairs,
        "replans": replans,
        "steps": steps,
        "tokens": 0,
    }


def run_react(task: Task) -> dict[str, Any]:
    store = dict(task.facts)
    steps = 0
    last = ""
    for fact in task.sources:
        last = store[fact]
        steps += 1
    store[task.target] = last
    steps += 1
    for fact, new_value in task.change_after_write.items():
        store[fact] = new_value
    stale = {store[task.target]} if store[task.target] in task.stale_values else set()
    if task.kind != "post_write_change":
        stale = set()
    return _result(store, stale=stale, repairs=0, replans=0, steps=steps)


def run_v2(task: Task) -> dict[str, Any]:
    store = dict(task.facts)
    steps = 0
    first = task.sources[0]
    bound = store[first]          # 计划期绑定
    steps += 1
    store[task.target] = bound
    steps += 1
    for fact, new_value in task.change_after_write.items():
        store[fact] = new_value
    stale = {store[task.target]} if store[task.target] in task.stale_values else set()
    if task.kind != "post_write_change":
        stale = set()
    return _result(store, stale=stale, repairs=0, replans=0, steps=steps)


def _compose(task: Task, store: dict[str, str]) -> str:
    values = {fact: store[fact] for fact in task.sources}
    if task.template:
        return task.template.format(**values)
    return task.joiner.join(values[fact] for fact in task.sources)


def _run_v3(task: Task, *, repair: bool) -> dict[str, Any]:
    store = dict(task.facts)
    steps = 0
    value = _compose(task, store)  # 执行期组合
    steps += 1
    store[task.target] = value
    steps += 1
    stale: set[str] = set()
    repairs = 0
    replans = 0
    for fact, new_value in task.change_after_write.items():
        store[fact] = new_value
        if repair:
            store[task.target] = _compose(task, store)
            repairs += 1
            steps += 1
        elif store[task.target] in task.stale_values:
            stale.add(store[task.target])
    for fact, new_value in task.unrelated_change.items():
        store[fact] = new_value
    if task.kind != "post_write_change":
        stale = set()
    # 无关变化不触发重规划：replans 始终为 0（这也是被验证的结论之一）
    return _result(store, stale=stale, repairs=repairs, replans=replans, steps=steps)


def run_v3_no_repair(task: Task) -> dict[str, Any]:
    return _run_v3(task, repair=False)


def run_v3_full(task: Task) -> dict[str, Any]:
    return _run_v3(task, repair=True)


POLICIES = {
    "react": run_react,
    "egaa_v2": run_v2,
    "v3_no_repair": run_v3_no_repair,
    "v3_full": run_v3_full,
}
