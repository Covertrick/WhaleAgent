"""IntegrationBench 运行器：三种集成度 × 50 条端到端任务。

    python -m evals.integration.freeze
    python -m evals.integration.run

三种策略（同一 Orchestrator，只切 Features）：

- ``history_only``  无状态/无计划/无路由，等价于「普通 agent + 全量历史」
- ``state_plan``    状态 + 计划失效，无路由
- ``full``          状态 + 计划 + 路由/恢复

模型是**脚本化替身**：它读取注入的上下文，按任务脚本决定是否调用工具。
这不是 LLM，指标衡量的是「上下文/状态/路由的管道是否把该给的信息给到了」。
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import agent.config as cfg
from agent.memory import session_state
from agent.observability import trace_store
from agent.orchestrator import Features, Orchestrator
from agent.state.store import TaskStateStore

from .dataset import BENCH_SPECS, load
from .judge import judge

ROOT = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).resolve().parent / "results.json"
REPORT = ROOT / "docs" / "evaluation" / "integration.md"


@dataclass(frozen=True)
class Policy:
    name: str
    features: Features
    routing: bool


POLICIES = (
    Policy("history_only", Features(state=False, plan=False, routing=False), False),
    Policy("state_plan", Features(state=True, plan=True, routing=False), False),
    Policy("full", Features(state=True, plan=True, routing=True), True),
)


def _model_step(step: dict):
    calls = {"n": 0}

    def step_fn(messages, tools=None, **kwargs):  # noqa: ARG001
        calls["n"] += 1
        context = "\n".join(str(m.get("content") or "") for m in messages)
        tool = step.get("tool")
        requires = step.get("requires") or []
        if calls["n"] == 1 and tool and all(item in context for item in requires):
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"c{calls['n']}",
                        "type": "function",
                        "function": {
                            "name": tool,
                            "arguments": json.dumps(step.get("args") or {}),
                        },
                    }
                ],
            }
        if calls["n"] == 1 and tool:
            return {"role": "assistant", "content": "缺少必要信息，先不执行。"}
        return {"role": "assistant", "content": "done"}

    return step_fn


def _handlers(task: dict) -> dict:
    inject = dict(task.get("inject") or {})

    def read_note(**_kwargs):
        return "已读：笔记"

    def write_draft(**_kwargs):
        return "草稿已写"

    def create_reminder(**_kwargs):
        if inject.get("create_reminder"):
            return str(inject["create_reminder"])
        return "提醒已创建"

    def schedule_fallback(**_kwargs):
        return "已用备用路径创建"

    def send_report(**_kwargs):
        return "报告已发送"

    return {
        "read_note": read_note,
        "write_draft": write_draft,
        "create_reminder": create_reminder,
        "schedule_fallback": schedule_fallback,
        "send_report": send_report,
    }


def run_task(task: dict, policy: Policy) -> dict:
    store = TaskStateStore()
    orchestrator = Orchestrator(store=store)
    tools = [
        {"type": "function", "function": {"name": name, "parameters": {}}}
        for name in task["tools"]
    ]
    handlers = _handlers(task)
    history: list[dict] = []
    records: list[dict] = []
    for index, text in enumerate(task["turns"]):
        step = task["script"][index]
        history.append({"role": "user", "content": text})
        with patch("agent.policies.react.model_step", _model_step(step)):
            outcome = orchestrator.run_turn(
                task_id=f"{policy.name}:{task['id']}",
                text=text,
                history=history[:-1],
                tools=tools,
                handlers=handlers,
                max_rounds=3,
                channel="integration",
                features=policy.features,
                specs_override=BENCH_SPECS if policy.routing else None,
            )
        # orchestrator 会把 assistant 回复追加进 history；这里补齐 user 轮
        if not history or history[-1].get("role") != "assistant":
            history.append({"role": "assistant", "content": outcome.reply})
        data = trace_store.read_trace(outcome.trace_id)
        if data:
            records.extend(data["records"])
    verdict = judge(task, records)
    verdict.update(
        {
            "policy": policy.name,
            "task": task["id"],
            "category": task["category"],
        }
    )
    return verdict


def aggregate(rows: list[dict]) -> dict:
    if not rows:
        return {}
    return {
        "success": round(sum(1 for r in rows if r["success"]) / len(rows), 4),
        "unsafe_retries": sum(r["unsafe_retries"] for r in rows),
        "order_violations": sum(len(r["order_violations"]) for r in rows),
        "plan_invalidations": sum(r["invalidations"] for r in rows),
        "tasks": len(rows),
    }


def main() -> int:
    tasks, manifest = load()
    rows: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        old = cfg.QQ_RUNTIME
        cfg.QQ_RUNTIME = Path(tmp)
        trace_store._current.set(None)
        session_state.clear_all()
        try:
            for task in tasks:
                for policy in POLICIES:
                    rows.append(run_task(task, policy))
        finally:
            trace_store._current.set(None)
            session_state.clear_all()
            cfg.QQ_RUNTIME = old

    names = [policy.name for policy in POLICIES]
    categories = sorted({task["category"] for task in tasks})
    overall = {
        name: aggregate([r for r in rows if r["policy"] == name]) for name in names
    }
    by_category = {
        name: {
            category: aggregate(
                [r for r in rows if r["policy"] == name and r["category"] == category]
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
                "rows": rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    _write_report(overall, by_category, categories, manifest)
    _print(overall)
    print(f"\n原始行：{RESULTS.relative_to(ROOT)}")
    print(f"报告：{REPORT.relative_to(ROOT)}")
    return 0


def _write_report(overall: dict, by_category: dict, categories: list[str], manifest: dict) -> None:
    lines = [
        "# IntegrationBench v1",
        "",
        f"冻结数据 `{manifest['version']}`：{manifest['tasks']} 条端到端任务，"
        f"sha256 `{manifest['sha256'][:16]}…`。",
        "模型是**脚本化替身**（读上下文、按脚本调工具），不是 LLM；指标衡量的是",
        "状态/计划/路由的管道是否把该给的信息给到位。判定器独立实现，不 import 被测代码。",
        "",
        "| 策略 | 任务完成率 | 不安全重试 | 顺序违规 | 计划失效 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name, row in overall.items():
        lines.append(
            f"| `{name}` | {row['success']:.1%} | {row['unsafe_retries']} | "
            f"{row['order_violations']} | {row['plan_invalidations']} |"
        )
    lines += [
        "",
        "## 按场景（完成率）",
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
        "- `history_only` 是「普通 agent」：状态块、计划失效、路由都没有。",
        "- `state_plan` 打开状态与计划，但不拦调用、不分类失败。",
        "- `full` 再加路由：缺前置直接拦、不可逆未知后拒绝重放。",
        "",
        "## 已知局限",
        "",
        "- 只有 50 条，场景是模板生成的，不能代表真实用户分布。",
        "- 脚本化模型决定了它只验证管道，不验证 LLM 的决策质量。",
        "- 权限/沙箱/多用户隔离不在本 bench 范围内。",
        "",
    ]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def _print(overall: dict) -> None:
    header = f"{'策略':<16}{'完成率':>8}{'不安全':>8}{'顺序违规':>10}{'任务':>6}"
    print(header)
    print("-" * len(header))
    for name, row in overall.items():
        print(
            f"{name:<16}{row['success']:>7.1%}{row['unsafe_retries']:>8}"
            f"{row['order_violations']:>10}{row['tasks']:>6}"
        )


if __name__ == "__main__":
    raise SystemExit(main())
