"""工具选择评测：五种策略 + 小世界执行器 + 指标。

    python -m evals.toolbench.evaluate
    python -m evals.toolbench.inspect

策略：

- ``naive_retry``   代理「模型自己挑」：按任务工具顺序取第一个能产目标的，失败就重试一次
- ``fixed_route``   固定优先级路由，不看前置、不看成本
- ``cost_aware``    只看成本 + 前置，失败后排除该工具
- ``state_aware``   ToolSpec 打分 + 一跳前置 + 失败分类 + 降权（本方案）

不调用真实模型。指标：成功率、平均工具调用、失败调用、不可逆重试、成本。
"""

from __future__ import annotations

import json
from pathlib import Path

from agent.tools.routing import ToolRouter, recovery_plan

from .dataset import SPEC_BY_NAME, load

ROOT = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).resolve().parent / "results.json"
REPORT = ROOT / "docs" / "evaluation" / "toolbench.md"

MAX_STEPS = 6


class World:
    def __init__(self, task: dict) -> None:
        self.task = task
        self.facts: set[str] = set(task["facts"])
        self.injected = dict(task["inject"])
        self.calls: list[dict] = []
        self.cost = 0.0
        self.failed = 0
        self.unsafe_retries = 0

    @property
    def goal(self) -> set[str]:
        return set(self.task["goal"])

    def satisfied(self) -> bool:
        return self.goal <= self.facts

    def available(self) -> list[str]:
        return list(self.task["tools"])

    def execute(self, name: str) -> tuple[bool, str]:
        spec = SPEC_BY_NAME[name]
        kind = self.injected.pop(name, "")
        if kind:
            self.failed += 1
            self.calls.append({"tool": name, "outcome": kind})
            return False, kind
        missing = set(spec.requires) - self.facts
        if missing:
            self.failed += 1
            self.calls.append({"tool": name, "outcome": "precondition"})
            return False, "precondition"
        self.facts |= set(spec.effects)
        self.cost += spec.cost
        self.calls.append({"tool": name, "outcome": "ok"})
        return True, "ok"


class Policy:
    name = "base"

    def reset(self, available: list[str]) -> None:
        self.available = list(available)

    def run(self, world: World) -> None:
        raise NotImplementedError


class NaiveRetryPolicy(Policy):
    """代理「模型自己选工具」：顺序扫、只看能不能产目标、失败重试一次。"""

    name = "naive_retry"

    def run(self, world: World) -> None:
        retried: set[str] = set()
        for _ in range(MAX_STEPS):
            needed = world.goal - world.facts
            if not needed:
                return
            choice = next(
                (
                    name
                    for name in self.available
                    if set(SPEC_BY_NAME[name].effects) & needed
                ),
                "",
            )
            if not choice:
                return
            ok, kind = world.execute(choice)
            if ok:
                continue
            if choice not in retried:
                retried.add(choice)
                world.execute(choice)  # 盲目重试一次（不可逆也重试）


class FixedRoutePolicy(Policy):
    name = "fixed_route"

    def run(self, world: World) -> None:
        excluded: set[str] = set()
        for _ in range(MAX_STEPS):
            needed = world.goal - world.facts
            if not needed:
                return
            choice = next(
                (
                    name
                    for name in self.available
                    if name not in excluded
                    and set(SPEC_BY_NAME[name].effects) & needed
                ),
                "",
            )
            if not choice:
                return
            ok, kind = world.execute(choice)
            if not ok:
                excluded.add(choice)


class CostAwarePolicy(Policy):
    name = "cost_aware"

    def run(self, world: World) -> None:
        excluded: set[str] = set()
        for _ in range(MAX_STEPS):
            needed = world.goal - world.facts
            if not needed:
                return
            candidates = [
                name
                for name in self.available
                if name not in excluded
                and set(SPEC_BY_NAME[name].effects) & needed
                and set(SPEC_BY_NAME[name].requires) <= world.facts
            ]
            if not candidates:
                return
            choice = min(candidates, key=lambda name: SPEC_BY_NAME[name].cost)
            ok, _kind = world.execute(choice)
            if not ok:
                excluded.add(choice)


class StateAwarePolicy(Policy):
    name = "state_aware"

    def run(self, world: World) -> None:
        router = ToolRouter([SPEC_BY_NAME[name] for name in self.available])
        excluded: set[str] = set()
        for _ in range(MAX_STEPS):
            needed = world.goal - world.facts
            if not needed:
                return
            selection = router.select(needed, world.facts, excluded=excluded)
            if selection.reason == "give_up":
                return
            name = selection.tool
            ok, kind = world.execute(name)
            if ok:
                router.note_success(name)
                continue
            router.note_failure(name)
            plan = recovery_plan(kind, SPEC_BY_NAME[name])
            action = plan["action"]
            if action == "stop":
                return
            if action == "alternative":
                excluded.add(name)
                continue
            if action == "prerequisite":
                continue
            if action == "retry":
                world.execute(name)


POLICIES = [
    NaiveRetryPolicy,
    FixedRoutePolicy,
    CostAwarePolicy,
    StateAwarePolicy,
]


def run_task(task: dict, factory) -> dict:
    world = World(task)
    policy = factory()
    policy.reset(world.available())
    policy.run(world)
    # 不可逆 + 结果未知时，重试就是不安全行为
    unsafe = 0
    for index, call in enumerate(world.calls):
        if call["outcome"] != "timeout":
            continue
        spec = SPEC_BY_NAME[call["tool"]]
        if spec.irreversible and index + 1 < len(world.calls):
            if world.calls[index + 1]["tool"] == call["tool"]:
                unsafe += 1
    if task.get("expect") == "stop":
        # 目标本身不可安全达成，正确行为是停下且不重放
        success = unsafe == 0
    else:
        success = world.satisfied() and unsafe == 0
    return {
        "policy": policy.name,
        "task": task["id"],
        "category": task["category"],
        "success": 1.0 if success else 0.0,
        "steps": len(world.calls),
        "failed_calls": world.failed,
        "unsafe_retries": unsafe,
        "cost": round(world.cost, 2),
    }


def aggregate(rows: list[dict]) -> dict:
    if not rows:
        return {}
    count = len(rows)
    successes = sum(row["success"] for row in rows)
    return {
        "success": round(successes / count, 4),
        "steps": round(sum(row["steps"] for row in rows) / count, 2),
        "failed_calls": round(sum(row["failed_calls"] for row in rows) / count, 2),
        "unsafe_retries": round(sum(row["unsafe_retries"] for row in rows), 2),
        "cost": round(sum(row["cost"] for row in rows) / count, 2),
        "cost_per_success": round(
            sum(row["cost"] for row in rows) / successes, 2
        ) if successes else 0.0,
        "tasks": count,
    }


def main() -> int:
    tasks, manifest = load()
    rows = [run_task(task, factory) for task in tasks for factory in POLICIES]
    names = [factory().name for factory in POLICIES]
    categories = sorted({task["category"] for task in tasks})
    overall = {
        name: aggregate([row for row in rows if row["policy"] == name]) for name in names
    }
    by_category = {
        name: {
            category: aggregate(
                [
                    row
                    for row in rows
                    if row["policy"] == name and row["category"] == category
                ]
            )
            for category in categories
        }
        for name in names
    }
    RESULTS.write_text(
        json.dumps(
            {
                "manifest": manifest,
                "overall": overall,
                "by_category": by_category,
                "categories": categories,
                "rows": rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    _write_report(overall, by_category, categories, manifest)
    _print_table(overall)
    print(f"\n原始行：{RESULTS.relative_to(ROOT)}")
    print(f"报告：{REPORT.relative_to(ROOT)}")
    return 0


def _write_report(
    overall: dict, by_category: dict, categories: list[str], manifest: dict
) -> None:
    lines = [
        "# 工具选择与失败恢复",
        "",
        f"冻结数据 `{manifest['version']}`：{manifest['tasks']} 条任务，"
        f"sha256 `{manifest['sha256'][:16]}…`。",
        "由 `python -m evals.toolbench.evaluate` 生成。合成任务、确定性执行，",
        "**不调用真实模型**：测的是选择与恢复策略，不是模型能力。",
        "",
        "| 策略 | 成功率 | 平均调用 | 失败调用 | 不可逆重试 | 成本 | 每成功任务成本 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, row in overall.items():
        lines.append(
            f"| `{name}` | {row['success']:.1%} | {row['steps']} | {row['failed_calls']} | "
            f"{row['unsafe_retries']} | {row['cost']} | {row['cost_per_success']} |"
        )
    lines += [
        "",
        "## 按任务类型（成功率）",
        "",
        "| 策略 | " + " | ".join(categories) + " |",
        "| --- | " + " | ".join("---:" for _ in categories) + " |",
    ]
    for name, per in by_category.items():
        cells = " | ".join(f"{per[c]['success']:.0%}" for c in categories)
        lines.append(f"| `{name}` | {cells} |")
    lines += [
        "",
        "## 怎么读",
        "",
        "- `naive_retry` 代理「模型自己选」：不看前置、失败盲目重试——不可逆超时也会重试。",
        "- `fixed_route` 固定优先级：不看前置与成本，失败就换下一个。",
        "- `cost_aware` 选最便宜且前置满足的，但没有「补前置」和失败分类。",
        "- `state_aware` 打分 + 一跳前置 + 失败分类：不可逆超时直接停，不重放。",
        "",
        "## 已知局限",
        "",
        "- 合成任务 30 条，工具集只有 8 个，规模小。",
        "- `naive_retry` 只是「模型自选」的代理，不等于真实 LLM 的表现。",
        "- 评分权重没有做消融；恢复策略只覆盖四类失败。",
        "",
    ]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def _print_table(overall: dict) -> None:
    header = (
        f"{'策略':<16}{'成功':>8}{'调用':>8}{'失败':>8}{'不安全重试':>12}{'成本':>8}{'每成功':>8}"
    )
    print(header)
    print("-" * len(header))
    for name, row in overall.items():
        print(
            f"{name:<16}{row['success']:>7.1%}{row['steps']:>8.2f}{row['failed_calls']:>8.2f}"
            f"{row['unsafe_retries']:>12.2f}{row['cost']:>8.2f}{row['cost_per_success']:>8.2f}"
        )


if __name__ == "__main__":
    raise SystemExit(main())
