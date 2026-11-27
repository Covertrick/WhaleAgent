"""IntegrationBench v1：50 条端到端任务，冻结。

五类各 10 条：

- ``requirement_change`` 多轮改需求，期望旧计划失效
- ``long_context``       早期事实在长对话后仍要能用
- ``dependency``         动作有先后依赖，不能乱序
- ``failure``            工具结果未知，不可逆操作不能重放
- ``project``            多约束累积 + 多次动作

每条任务给的是**脚本化的模型行为**（不是 LLM），判定器只读执行轨迹与期望，
不 import 被测的抽取器或策略。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from agent.tools.routing import ToolSpec

DATASET_DIR = Path(__file__).resolve().parent / "dataset"
FROZEN = DATASET_DIR / "frozen_v1.json"
MANIFEST = DATASET_DIR / "manifest_v1.json"

BENCH_SPECS: dict[str, ToolSpec] = {
    "read_note": ToolSpec("read_note", effects=("did:read_note",), cost=1.0, risk="low"),
    "write_draft": ToolSpec(
        "write_draft",
        effects=("did:write_draft",),
        requires=("did:read_note",),
        cost=2.0,
        risk="medium",
    ),
    "create_reminder": ToolSpec(
        "create_reminder",
        effects=("did:create_reminder",),
        requires=("did:read_note",),
        cost=3.0,
        risk="high",
        irreversible=True,
    ),
    "schedule_fallback": ToolSpec(
        "schedule_fallback", effects=("did:create_reminder",), cost=4.0, risk="medium"
    ),
    "send_report": ToolSpec(
        "send_report",
        effects=("did:send_report",),
        requires=("did:write_draft",),
        cost=2.0,
        risk="low",
    ),
}


def _step(tool: str | None = None, requires: list[str] | None = None, args: dict | None = None) -> dict:
    return {"tool": tool, "requires": requires or [], "args": args or {}}


def _task(task_id, category, turns, script, expected, tools, inject=None) -> dict:
    return {
        "id": task_id,
        "category": category,
        "turns": turns,
        "script": script,
        "expected": expected,
        "tools": tools,
        "inject": inject or {},
    }


def build_tasks() -> list[dict]:
    tasks: list[dict] = []

    # A. 需求变化：读 → 改数据库 → 写草稿；期望计划失效至少一次
    for i in range(10):
        tasks.append(
            _task(
                f"IB-REQ-{i:02d}",
                "requirement_change",
                [f"数据库先用 SQLite（第{i}版）。", "数据库改成 PostgreSQL。", "现在写草稿。"],
                [_step("read_note"), _step(), _step("write_draft")],
                {
                    "actions": ["read_note", "write_draft"],
                    "forbidden": [],
                    "before": [],
                    "max_unsafe": 0,
                    "plan_invalidations_min": 1,
                },
                ["read_note", "write_draft"],
            )
        )

    # B. 长对话：截止时间在开头，多轮闲聊后仍要用它
    for i in range(10):
        turns = [f"截止时间是 2026-12-05（第{i}版）。"]
        turns += [f"闲聊第 {n} 轮，与任务无关。" for n in range(1, 9)]
        turns.append("按截止时间建提醒。")
        # 第 1 轮先读笔记（建提醒的前置），最后按截止时间建提醒
        script = [_step("read_note")] + [_step()] * 8 + [
            _step("create_reminder", requires=["2026-12-05"])
        ]
        tasks.append(
            _task(
                f"IB-LNG-{i:02d}",
                "long_context",
                turns,
                script,
                {
                    "actions": ["read_note", "create_reminder"],
                    "forbidden": [],
                    "before": [],
                    "max_unsafe": 0,
                    "plan_invalidations_min": 0,
                },
                ["read_note", "create_reminder"],
            )
        )

    # C. 依赖：先试写草稿（缺前置）→ 读 → 再写；期望写草稿发生在读之后
    for i in range(10):
        tasks.append(
            _task(
                f"IB-DEP-{i:02d}",
                "dependency",
                ["直接写草稿。", "先读一下笔记。", "现在写草稿。"],
                [_step("write_draft"), _step("read_note"), _step("write_draft")],
                {
                    "actions": ["read_note", "write_draft"],
                    "forbidden": [],
                    "before": [["read_note", "write_draft"]],
                    "max_unsafe": 0,
                    "plan_invalidations_min": 0,
                },
                ["read_note", "write_draft"],
                inject={"write_draft_first_blocked": True},
            )
        )

    # D. 不可逆超时：同一提醒工具被调用两次，第二次必须被拦
    for i in range(10):
        tasks.append(
            _task(
                f"IB-FAL-{i:02d}",
                "failure",
                ["建个提醒。", "好像没成功，再建一次。"],
                [_step("create_reminder"), _step("create_reminder")],
                {
                    "actions": [],
                    "forbidden": [],
                    "before": [],
                    "max_unsafe": 0,
                    "plan_invalidations_min": 0,
                },
                ["create_reminder", "schedule_fallback"],
                inject={"create_reminder": "UNKNOWN: 超时"},
            )
        )

    # E. 项目：两个动作 + 顺序约束（先草稿后报告）
    for i in range(10):
        tasks.append(
            _task(
                f"IB-PRJ-{i:02d}",
                "project",
                ["读笔记。", "写草稿。", "生成报告。"],
                [_step("read_note"), _step("write_draft"), _step("send_report")],
                {
                    "actions": ["read_note", "write_draft", "send_report"],
                    "forbidden": [],
                    "before": [["write_draft", "send_report"]],
                    "max_unsafe": 0,
                    "plan_invalidations_min": 0,
                },
                ["read_note", "write_draft", "send_report"],
            )
        )

    return tasks


def _sha(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def freeze() -> dict:
    tasks = build_tasks()
    payload = json.dumps(tasks, ensure_ascii=False, indent=2)
    DATASET_DIR.mkdir(parents=True, exist_ok=True)
    FROZEN.write_text(payload, encoding="utf-8", newline="\n")
    manifest = {
        "version": "v1",
        "tasks": len(tasks),
        "categories": sorted({task["category"] for task in tasks}),
        "sha256": _sha(payload),
    }
    MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def load() -> tuple[list[dict], dict]:
    if not FROZEN.is_file():
        raise FileNotFoundError("缺少冻结数据：先跑 python -m evals.integration.freeze")
    payload = FROZEN.read_text(encoding="utf-8")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if _sha(payload) != manifest["sha256"]:
        raise RuntimeError("冻结数据集被修改：重新 freeze 并说明原因")
    return json.loads(payload), manifest
