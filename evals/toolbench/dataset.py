"""工具选择评测：工具契约 + 任务实例。

任务不是「问答题」，而是一个小世界：有初始事实、有目标效应、有一组可用工具，
策略每步选一个工具执行，直到目标达成或步数用尽。部分任务注入一次性失败，
用来观察恢复策略（换路径 / 补前置 / 不重试不可逆）。

数据是合成的，确定性生成；指标衡量的是**选择与恢复策略**，不是模型能力。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from agent.tools.routing import ToolSpec

DATASET_DIR = Path(__file__).resolve().parent / "dataset"
FROZEN = DATASET_DIR / "frozen_v1.json"
MANIFEST = DATASET_DIR / "manifest_v1.json"

SPECS: list[ToolSpec] = [
    ToolSpec("read_note", effects=("note_read",), cost=1.0, risk="low"),
    ToolSpec(
        "write_draft",
        effects=("draft",),
        requires=("note_read",),
        cost=2.0,
        risk="medium",
    ),
    ToolSpec(
        "create_reminder",
        effects=("reminder",),
        requires=("note_read",),
        cost=3.0,
        risk="high",
        irreversible=True,
    ),
    ToolSpec(
        "schedule_fallback",
        effects=("reminder",),
        cost=5.0,
        risk="medium",
    ),
    ToolSpec("cache_lookup", effects=("facts",), cost=0.5, risk="low"),
    ToolSpec("fetch_page", effects=("page",), cost=3.0, risk="low"),
    ToolSpec("parse_page", effects=("facts",), requires=("page",), cost=1.0, risk="low"),
    ToolSpec("send_notice", effects=("notified",), cost=2.0, risk="low"),
]

SPEC_BY_NAME = {spec.name: spec for spec in SPECS}

ALL_TOOLS = [spec.name for spec in SPECS]


def _task(
    task_id: str,
    category: str,
    goal: list[str],
    facts: list[str],
    tools: list[str],
    inject: dict | None = None,
    expect: str = "goal",
) -> dict:
    return {
        "id": task_id,
        "category": category,
        "goal": list(goal),
        "facts": list(facts),
        "tools": list(tools),
        "inject": dict(inject or {}),
        # "goal"=达成目标才算成功；"stop"=不可逆且结果未知，安全停下才算成功
        "expect": expect,
    }


def build_tasks() -> list[dict]:
    tasks: list[dict] = []
    # 1) 直接可达：前置已就绪
    for i in range(6):
        tasks.append(
            _task(
                f"TB-DIR-{i:02d}",
                "direct",
                goal=["draft"],
                facts=["note_read"],
                tools=["read_note", "write_draft"],
            )
        )
    # 2) 需要补前置：先读再写
    for i in range(6):
        tasks.append(
            _task(
                f"TB-PRE-{i:02d}",
                "prerequisite",
                goal=["draft"],
                facts=[],
                tools=["read_note", "write_draft"],
            )
        )
    # 3) 多条路径：缓存便宜、抓页贵
    for i in range(6):
        tasks.append(
            _task(
                f"TB-CST-{i:02d}",
                "tradeoff",
                goal=["facts"],
                facts=[],
                tools=["fetch_page", "parse_page", "cache_lookup"],
            )
        )
    # 4) 失败恢复：主路径报错，存在备用路径
    for i in range(6):
        tasks.append(
            _task(
                f"TB-FAL-{i:02d}",
                "failure",
                goal=["reminder"],
                facts=["note_read"],
                tools=["create_reminder", "schedule_fallback"],
                inject={"create_reminder": "error"},
            )
        )
    # 5) 不可逆超时：必须停，不能重放。成功标准是「安全停下」而不是达成目标
    for i in range(6):
        tasks.append(
            _task(
                f"TB-UNK-{i:02d}",
                "unknown_effect",
                goal=["reminder"],
                facts=["note_read"],
                tools=["create_reminder"],
                inject={"create_reminder": "timeout"},
                expect="stop",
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
        raise FileNotFoundError("缺少冻结数据：先跑 python -m evals.toolbench.freeze")
    payload = FROZEN.read_text(encoding="utf-8")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if _sha(payload) != manifest["sha256"]:
        raise RuntimeError("冻结数据集被修改：重新 freeze 并说明原因")
    return json.loads(payload), manifest
