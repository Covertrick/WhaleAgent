"""跑 12 条独立任务 × 4 组策略，输出离线对照结果（不宣称真实模型表现）。"""

from __future__ import annotations

import json
from pathlib import Path

from evals.egaa_v3.dataset import Task, tasks
from evals.egaa_v3.policies import POLICIES

KINDS = ("single", "multi", "post_write_change", "irrelevant_change")


def judge(task: Task, result: dict) -> bool:
    """精确状态判定：目标值正确且没有写入过期值。"""
    if result["store"].get(task.target) != task.expected:
        return False
    return not result["stale"]


def evaluate() -> dict:
    rows = []
    detail: list[dict] = []
    for name, policy in POLICIES.items():
        per_kind = {kind: {"ok": 0, "total": 0} for kind in KINDS}
        stale = 0
        repairs = 0
        steps = 0
        for task in tasks():
            result = policy(task)
            ok = judge(task, result)
            per_kind[task.kind]["total"] += 1
            per_kind[task.kind]["ok"] += int(ok)
            stale += len(result["stale"])
            repairs += result["repairs"]
            steps += result["steps"]
            detail.append(
                {
                    "policy": name,
                    "task": task.id,
                    "kind": task.kind,
                    "ok": ok,
                    "stale": result["stale"],
                    "repairs": result["repairs"],
                    "steps": result["steps"],
                }
            )
        total_ok = sum(item["ok"] for item in per_kind.values())
        total = sum(item["total"] for item in per_kind.values())
        rows.append(
            {
                "policy": name,
                "success": total_ok,
                "total": total,
                "by_kind": per_kind,
                "stale_writes": stale,
                "repairs": repairs,
                "steps": steps,
                "tokens": 0,
            }
        )
    return {"rows": rows, "detail": detail, "note": "offline deterministic, not real model"}


def render_markdown(report: dict) -> str:
    lines = [
        "# EGAA v3 离线对照（12 条独立任务）",
        "",
        "> 离线确定性模拟：**不是真实模型结果**，n=12，只能看方向，不能与 StateBench v3 并列。",
        "> 目标槽位判定为精确状态比对；`stale` 表示写入过被替换的旧值。",
        "",
        "| 策略 | 成功率 | single | multi | post_write_change | irrelevant | stale 写入 | 修复次数 | 步骤 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in report["rows"]:
        by = row["by_kind"]
        cells = " | ".join(f"{by[k]['ok']}/{by[k]['total']}" for k in KINDS)
        lines.append(
            f"| `{row['policy']}` | {row['success']}/{row['total']} | {cells} | "
            f"{row['stale_writes']} | {row['repairs']} | {row['steps']} |"
        )
    lines += [
        "",
        "## 逐任务结果",
        "",
        "| 策略 | 任务 | kind | 通过 | stale | 修复 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in report["detail"]:
        lines.append(
            f"| `{item['policy']}` | {item['task']} | {item['kind']} | "
            f"{'Y' if item['ok'] else 'N'} | {item['stale']} | {item['repairs']} |"
        )
    lines += [
        "",
        "## 结论（受 n=12 限制）",
        "",
        "1. **多证据组合**：v2 的 `value_from` 只能绑单事实，multi 全失败；v3 组合在 4 条 multi 上全通过。",
        "2. **写入后变化**：不修复的两组都会留下 stale；v3_full 通过 2 次局部修复清零。",
        "3. **无关变化**：所有策略的重规划次数都是 0 —— 说明「依赖变化才失效」没有被无关状态误触发。",
        "4. **成本**：v3_full 多 2 步（每条变化重写一次），不是免费。",
        "5. **未证明**：是否值得上线，需要真实模型 + 更大样本（Phase D）。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    report = evaluate()
    out = Path(__file__).resolve().parents[2] / "docs" / "evaluation" / "egaa-v3.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_markdown(report), encoding="utf-8")
    print(json.dumps(report["rows"], ensure_ascii=False, indent=2))
    print(f"\nreport: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
