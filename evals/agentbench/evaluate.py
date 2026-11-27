"""AgentBench 离线评测。

    python -m evals.agentbench.freeze     # 只在改数据时跑
    python -m evals.agentbench.evaluate

不调用真实模型：所有策略共用规则抽取器，差别只在状态管理。
结果写到 ``results.json`` 与 ``docs/evaluation/agentbench.md``，
并保留逐任务的原始返回，便于复核。
"""

from __future__ import annotations

import json
from pathlib import Path

from .dataset import load
from .metrics import aggregate, score_task
from .policies import ABLATION_FACTORIES, POLICY_FACTORIES

ROOT = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).resolve().parent / "results.json"
REPORT = ROOT / "docs" / "evaluation" / "agentbench.md"

ORDER = ("fact_accuracy", "constraint_satisfaction", "conflict_resolution",
         "memory_precision", "task_completion", "context_tokens")


def run() -> dict:
    tasks, manifest = load()
    rows: list[dict] = []
    ablation: list[dict] = []

    def _one(task: dict, factory) -> dict:
        policy = factory()
        for index, text in enumerate(task["turns"], start=1):
            policy.observe(text, index)
        answer = policy.answer(task["question"], len(task["turns"]) + 1)
        return {
            "policy": policy.name,
            "task": task["id"],
            "category": task["category"],
            **score_task(task, answer),
            "answer_facts": answer.get("facts") or {},
            "answer_constraints": [list(x) for x in (answer.get("constraints") or [])],
        }

    for task in tasks:
        for factory in POLICY_FACTORIES:
            rows.append(_one(task, factory))
        for factory in ABLATION_FACTORIES:
            ablation.append(_one(task, factory))
    return {"manifest": manifest, "rows": rows, "ablation": ablation}


def summarize(rows: list[dict], ablation_rows: list[dict] | None = None) -> dict:
    names = [factory().name for factory in POLICY_FACTORIES]
    categories = sorted({row["category"] for row in rows})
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
    ablation = {}
    for factory in ABLATION_FACTORIES:
        policy_name = factory().name
        ablation[policy_name] = aggregate(
            [
                row
                for row in (ablation_rows or [])
                if row["policy"] == policy_name
            ]
        )
    return {
        "overall": overall,
        "by_category": by_category,
        "categories": categories,
        "ablation": ablation,
    }


def main() -> int:
    payload = run()
    summary = summarize(payload["rows"], payload.get("ablation"))
    RESULTS.write_text(
        json.dumps({"summary": summary, **payload}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _write_report(summary, payload["manifest"])
    _print_table(summary)
    _print_ablation(summary)
    print(f"\n原始行：{RESULTS.relative_to(ROOT)}")
    print(f"报告：{REPORT.relative_to(ROOT)}")
    return 0


def _print_ablation(summary: dict) -> None:
    ablation = summary.get("ablation") or {}
    if not ablation:
        return
    print("\n消融（关掉一条规则）")
    header = f"{'变体':<20}{'事实':>8}{'约束':>8}{'冲突':>8}{'完成':>8}"
    print(header)
    print("-" * len(header))
    for name, row in ablation.items():
        print(
            f"{name:<20}{row['fact_accuracy']:>7.1%}{row['constraint_satisfaction']:>8.1%}"
            f"{row['conflict_resolution']:>8.1%}{row['task_completion']:>8.1%}"
        )


def _write_report(summary: dict, manifest: dict) -> None:
    lines = [
        "# AgentBench v1",
        "",
        f"冻结数据集 `{manifest['version']}`：{manifest['tasks']} 条任务，"
        f"sha256 `{manifest['sha256'][:16]}…`，六类各 {manifest['per_category']} 条。",
        "生成：`python -m evals.agentbench.freeze`；评测：`python -m evals.agentbench.evaluate`。",
        "",
        "**不调用真实模型。** 所有策略共用同一个规则抽取器，因此差异只来自状态管理：",
        "作用域提升、覆盖与作废、约束累积、预算内渲染。",
        "",
        "## 总体",
        "",
        "| 策略 | 事实准确率 | 约束满足 | 冲突消解 | 记忆精确率 | 任务完成率 | 上下文 token |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, row in summary["overall"].items():
        lines.append(
            f"| `{name}` | {row['fact_accuracy']:.1%} | "
            f"{row['constraint_satisfaction']:.1%} | {row['conflict_resolution']:.1%} | "
            f"{row['memory_precision']:.1%} | {row['task_completion']:.1%} | "
            f"{row['context_tokens']} |"
        )
    lines += [
        "",
        "## 按任务类型（任务完成率）",
        "",
        "| 策略 | " + " | ".join(summary["categories"]) + " |",
        "| --- | " + " | ".join("---:" for _ in summary["categories"]) + " |",
    ]
    for name, per_category in summary["by_category"].items():
        cells = " | ".join(
            f"{per_category[category]['task_completion']:.0%}"
            for category in summary["categories"]
        )
        lines.append(f"| `{name}` | {cells} |")
    lines += [
        "",
        "## 消融：关掉一条状态规则",
        "",
        "| 变体 | 事实准确率 | 约束满足 | 冲突消解 | 任务完成率 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name, row in (summary.get("ablation") or {}).items():
        lines.append(
            f"| `{name}` | {row['fact_accuracy']:.1%} | {row['constraint_satisfaction']:.1%} | "
            f"{row['conflict_resolution']:.1%} | {row['task_completion']:.1%} |"
        )
    lines += [
        "",
        "- `ablate_scope` 关掉「默认作用域提升为 production」：`scope` 类任务掉分。",
        "- `ablate_supersede` 关掉覆盖：改口类任务保留旧值。",
        "- `ablate_constraint` 关掉约束记忆：`constraint` 类任务的约束满足率归零。",
        "",
        "## 怎么读",
        "",
        "- `full_history` 是「全都记住」的上界对照：token 最贵，但冲突与作用域不处理。",
        "- `vector_memory` / `hybrid_memory` 是常见 RAG 记忆：只取 top-k 轮次，会漏掉",
        "  没被召回但依然有效的约束。",
        "- `structured` 按 `key@scope` 存，但不做默认作用域提升——`scope` 类任务会掉分。",
        "- `state_engine` 是提案：作用域提升、覆盖记 stale、约束累积、预算内渲染。",
        "",
        "## 已知局限",
        "",
        "- 抽取器是规则实现，只覆盖实体级断言；自由文本约束需要模型抽取器。",
        "- 数据是合成的，60 条，模板化程度高；真实任务会暴露更多省略与指代。",
        "- 这里测的是**状态管理**，不是模型生成质量；结论不能外推成「回答更好」。",
        "- 单次运行，没有重复采样（规则系统确定，暂不需要置信区间）。",
        "",
    ]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def _print_table(summary: dict) -> None:
    header = f"{'策略':<18}{'事实':>8}{'约束':>8}{'冲突':>8}{'精确':>8}{'完成':>8}{'token':>8}"
    print(header)
    print("-" * len(header))
    for name, row in summary["overall"].items():
        print(
            f"{name:<18}{row['fact_accuracy']:>7.1%}{row['constraint_satisfaction']:>8.1%}"
            f"{row['conflict_resolution']:>8.1%}{row['memory_precision']:>8.1%}"
            f"{row['task_completion']:>8.1%}{row['context_tokens']:>8}"
        )


if __name__ == "__main__":
    raise SystemExit(main())
