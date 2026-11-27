"""状态感知的工具选择与失败恢复。

工具不再是「名字 + 函数」，而是带契约的 ``ToolSpec``：能力、前置条件、
副作用、成本、风险、是否可逆。选择器根据**当前世界状态**与历史失败决定下一步，
而不是把选择完全交给模型。

两条硬规则：

1. 前置条件不满足时，先去做缺少的前置（一跳前瞻），而不是硬调；
2. 失败分类决定恢复动作，且**不可逆操作超时一律不重试**——这条不交给模型判断。

评分公式是设计假设，不是已证明结论；``evals/toolbench`` 用它和三个基线对比。
"""

from __future__ import annotations

from dataclasses import dataclass, field

RISK_WEIGHT = {"low": 0.0, "medium": 0.15, "high": 0.35}

W_COVERAGE = 0.55
W_PRECOND = 0.20
W_COST = 0.10
W_RISK = 0.10
W_FAILURE = 0.05

FAILURE_KINDS = ("timeout", "precondition", "error", "empty")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    effects: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    cost: float = 1.0
    risk: str = "low"
    irreversible: bool = False
    alternative: str = ""

    def produces(self, needed: set[str]) -> set[str]:
        return set(self.effects) & needed


@dataclass
class Selection:
    tool: str = ""
    score: float = 0.0
    reason: str = "none"  # direct | prerequisite | alternative | give_up
    satisfied: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()


class ToolRouter:
    """按目标效应 + 世界状态 + 失败历史选工具。"""

    def __init__(self, specs: list[ToolSpec]) -> None:
        self.specs = {spec.name: spec for spec in specs}
        self._failures: dict[str, int] = {}
        max_cost = max((spec.cost for spec in specs), default=1.0) or 1.0
        self._max_cost = max_cost

    # —— 反馈 ——
    def note_failure(self, tool: str) -> None:
        self._failures[tool] = self._failures.get(tool, 0) + 1

    def note_success(self, tool: str) -> None:
        self._failures.pop(tool, None)

    def failure_count(self, tool: str) -> int:
        return self._failures.get(tool, 0)

    # —— 打分 ——
    def score(self, spec: ToolSpec, needed: set[str], world: set[str]) -> float:
        coverage = len(spec.produces(needed)) / len(needed) if needed else 0.0
        precond = 1.0 if set(spec.requires) <= world else 0.0
        cost = min(1.0, spec.cost / self._max_cost)
        risk = RISK_WEIGHT.get(spec.risk, 0.0)
        penalty = min(1.0, self.failure_count(spec.name))
        return (
            W_COVERAGE * coverage
            + W_PRECOND * precond
            - W_COST * cost
            - W_RISK * risk
            - W_FAILURE * penalty
        )

    def candidates(self) -> list[ToolSpec]:
        return list(self.specs.values())

    def select(
        self, needed: set[str], world: set[str], *, excluded: set[str] | None = None
    ) -> Selection:
        excluded = set(excluded or ())
        useful = [
            spec
            for spec in self.specs.values()
            if spec.name not in excluded and spec.produces(needed)
        ]
        if not useful:
            return Selection(reason="give_up")

        runnable = [spec for spec in useful if set(spec.requires) <= world]
        if runnable:
            ranked = sorted(
                runnable, key=lambda spec: self.score(spec, needed, world), reverse=True
            )
            best = ranked[0]
            if len(ranked) > 1:
                return Selection(
                    tool=best.name,
                    score=round(self.score(best, needed, world), 4),
                    reason="alternative",
                )
            return Selection(
                tool=best.name,
                score=round(self.score(best, needed, world), 4),
                reason="direct",
            )

        # 一跳前瞻：挑一个能补上缺失前置的工具
        missing: set[str] = set()
        for spec in useful:
            missing |= set(spec.requires) - world
        if not missing:
            return Selection(reason="give_up")
        helpers = [
            spec
            for spec in self.specs.values()
            if spec.name not in excluded
            and spec.produces(missing)
            and set(spec.requires) <= world
        ]
        if not helpers:
            return Selection(
                reason="give_up",
                missing=tuple(sorted(missing)),
            )
        best = max(helpers, key=lambda spec: self.score(spec, missing, world))
        return Selection(
            tool=best.name,
            score=round(self.score(best, missing, world), 4),
            reason="prerequisite",
            missing=tuple(sorted(missing)),
        )


def classify_failure(kind: str, spec: ToolSpec) -> str:
    """失败类型 → 恢复动作。不可逆 + 结果未知一律 stop。"""
    if kind == "timeout":
        return "stop" if spec.irreversible else "retry"
    if kind == "precondition":
        return "prerequisite"
    if kind in ("error", "empty"):
        return "alternative"
    return "alternative"


def recovery_plan(
    kind: str, spec: ToolSpec
) -> dict:
    """给调用方的结构化恢复建议（不含具体工具，由 router 再选）。"""
    action = classify_failure(kind, spec)
    notes = {
        "retry": "可重试：同参数再执行一次，计入重试预算",
        "alternative": "换路径：把该工具加入排除集，重新选择",
        "prerequisite": "补前置：先产出缺少的世界状态，再回来",
        "stop": "停止：副作用未知且不可逆，不自动重放",
    }
    return {
        "action": action,
        "tool": spec.name,
        "irreversible": spec.irreversible,
        "note": notes[action],
    }
