"""最小 Planner：把任务规格编译成带 value_from 的 PlanNode 图。

这是 Phase C 缺失的「计划对象」原型：运行时当前只有事实集合 + 步骤名，
没有节点图，所以组合/依赖图/动作校验无处挂载。本模块先把这个对象造出来，
并复用 v3 原型的 compose/verify 做执行前校验。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent.algorithms.planner import plan_errors
from agent.algorithms.types import BeliefState, PlanNode
from agent.algorithms.v3 import compose_value, evidence_graph, verify_action


@dataclass(frozen=True)
class TaskSpec:
    reads: tuple[str, ...]          # 需要读取的事实 key
    write_target: str               # 写入目标
    value_facts: tuple[str, ...]    # 组合所需事实
    template: str = ""              # 可选模板，如 "{a}-{b}"
    joiner: str = " / "


def compile_task(spec: TaskSpec) -> list[PlanNode]:
    nodes: list[PlanNode] = []
    reads: list[str] = []
    for index, fact in enumerate(spec.reads):
        node = PlanNode(
            id=f"read_{index}",
            action="read_fact",
            args={"fact_key": fact},
            requires_evidence=[fact],
        )
        nodes.append(node)
        reads.append(node.id)
    write = PlanNode(
        id="write",
        action="write_fact",
        args={
            "target": spec.write_target,
            "value_from": {
                "facts": list(spec.value_facts),
                **({"template": spec.template} if spec.template else {}),
                **({"joiner": spec.joiner} if not spec.template else {}),
            },
        },
        depends_on_nodes=reads,
        requires_evidence=list(spec.value_facts),
    )
    nodes.append(write)
    validation = plan_errors(nodes)
    if not validation.valid:
        raise ValueError(f"计划非法: {validation.error_code} {validation.details}")
    return nodes


def prepare(nodes: list[PlanNode], belief: BeliefState) -> dict[str, Any]:
    """执行前：合成参数 + 动作校验；任何非法都返回 ok=False。"""
    write = next((n for n in nodes if n.id == "write"), None)
    if write is None:
        return {"ok": False, "reason": "no_write_node"}
    try:
        composed = compose_value(write, belief)
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}
    args = {"target": write.args.get("target"), "value": composed.value}
    ok, why = verify_action(write, args, belief)
    return {
        "ok": ok,
        "reason": why,
        "value": composed.value,
        "sources": composed.sources,
        "graph": evidence_graph(nodes),
    }
