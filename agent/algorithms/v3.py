"""EGAA v3 研究原型：只做 v2 缺的四件事，不改 v2 与冻结评测。

- 多证据组合（value_from 支持 facts 列表 + 模板/连接符）
- 证据依赖图（fact ↔ node 双向索引、孤儿节点）
- 动作校验（执行前核对依赖证据与合成值）
- 有界回退决策（计划连续失败时切 ReAct 的阈值判断，不在本模块执行工具）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from agent.algorithms.planner import ResolveError
from agent.algorithms.types import BeliefState, PlanNode
from agent.algorithms.evidence import current_evidence


@dataclass(frozen=True)
class Composed:
    value: str
    sources: tuple[str, ...]


def compose_value(node: PlanNode, belief: BeliefState) -> Composed:
    """支持单事实、多事实列表、模板三种写法。"""
    spec = node.args.get("value_from")
    if not isinstance(spec, dict):
        raise ResolveError("缺少 value_from")
    keys: list[str] = []
    single = spec.get("fact_key")
    if isinstance(single, str) and single:
        keys = [single]
    facts = spec.get("facts")
    if isinstance(facts, (list, tuple)):
        keys = [str(item) for item in facts if str(item)]
    if not keys:
        raise ResolveError("value_from 未指定事实")
    values: dict[str, str] = {}
    for key in keys:
        evidence = current_evidence(belief, key)
        if evidence is None:
            raise ResolveError(f"当前证据不可用: {key}")
        values[key] = str(evidence.value)
    template = spec.get("template")
    if isinstance(template, str) and template:
        try:
            rendered = template.format(**values)
        except (KeyError, IndexError) as exc:
            raise ResolveError(f"模板占位缺失: {exc}") from exc
    else:
        joiner = str(spec.get("joiner") or " / ")
        rendered = joiner.join(values[key] for key in keys)
    return Composed(rendered, tuple(keys))


def evidence_graph(nodes: Iterable[PlanNode]) -> dict[str, Any]:
    """fact → 使用它的节点；node → 依赖的事实；以及不依赖任何证据的节点。"""
    by_fact: dict[str, list[str]] = {}
    by_node: dict[str, list[str]] = {}
    orphans: list[str] = []
    for node in nodes:
        facts: list[str] = list(node.requires_evidence or [])
        spec = node.args.get("value_from") if isinstance(node.args, dict) else None
        if isinstance(spec, dict):
            if isinstance(spec.get("fact_key"), str):
                facts.append(str(spec["fact_key"]))
            for item in spec.get("facts") or []:
                facts.append(str(item))
        facts = [fact for fact in dict.fromkeys(facts) if fact]
        by_node[node.id] = facts
        if not facts:
            orphans.append(node.id)
        for fact in facts:
            by_fact.setdefault(fact, []).append(node.id)
    return {"by_fact": by_fact, "by_node": by_node, "orphans": orphans}


def verify_action(
    node: PlanNode, args: dict[str, Any], belief: BeliefState
) -> tuple[bool, str]:
    """执行前校验：依赖证据都在、合成值与当前证据一致。"""
    spec = node.args.get("value_from") if isinstance(node.args, dict) else None
    if not isinstance(spec, dict):
        return True, "no_evidence_binding"
    try:
        composed = compose_value(node, belief)
    except ResolveError as exc:
        return False, str(exc)
    provided = args.get("value")
    if provided is not None and str(provided) != composed.value:
        return False, "value_mismatch_with_evidence"
    return True, "ok"


def should_fallback(
    attempts: int,
    *,
    max_attempts: int = 2,
    last_error: str = "",
) -> tuple[bool, str]:
    """有界回退：计划修复连续失败后，建议切 ReAct。"""
    if attempts >= max(1, int(max_attempts)):
        return True, f"attempts={attempts}>=max={max_attempts}"
    if "EXPRESSIVE" in (last_error or "").upper():
        return True, "plan_not_expressive"
    return False, f"attempts={attempts}"
