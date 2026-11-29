"""Studio 只读索引：评测结果、System 自检、Playground 离线对照。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


KIND_BY_PATH = (
    ("whalebench", "whalebench"),
    ("statebench", "statebench"),
    ("egaa_v3", "planning"),
    ("dreaming_llm", "memory"),
    ("injection", "security"),
)


def _kind(path: str) -> str:
    for needle, kind in KIND_BY_PATH:
        if needle in path:
            return kind
    return "other"


def list_evaluations() -> dict[str, Any]:
    """扫描真实评测结果 JSON，不编造汇总。"""
    items: list[dict[str, Any]] = []
    for path in sorted(ROOT.glob("evals/**/results/*.json")) + sorted(
        ROOT.glob("evals/**/results*.json")
    ):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        items.append(
            {
                "name": path.stem,
                "path": str(path.relative_to(ROOT)).replace("\\", "/"),
                "model": data.get("model") or "",
                "tasks": data.get("tasks"),
                "passed": data.get("passed"),
                "success_rate": data.get("success_rate"),
                "generated_at": data.get("generated_at") or "",
                "mtime": int(path.stat().st_mtime),
                "kind": _kind(str(path)),
            }
        )
    items.sort(key=lambda item: item["mtime"], reverse=True)
    kinds: dict[str, dict[str, int]] = {}
    for item in items:
        bucket = kinds.setdefault(item["kind"], {"files": 0, "tasks": 0, "passed": 0})
        bucket["files"] += 1
        if isinstance(item.get("tasks"), int):
            bucket["tasks"] += item["tasks"]
        if isinstance(item.get("passed"), int):
            bucket["passed"] += item["passed"]
    ordered = dict(sorted(kinds.items(), key=lambda kv: -kv[1]["files"]))
    return {"recorded": bool(items), "items": items, "by_kind": ordered}


def system_doctor() -> dict[str, Any]:
    from agent.ops.doctor import run_checks

    checks = run_checks()
    errors = [c for c in checks if not c["ok"] and c["severity"] == "error"]
    return {
        "recorded": True,
        "checks": checks,
        "errors": len(errors),
        "warnings": len([c for c in checks if not c["ok"] and c["severity"] != "error"]),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def playground_compare(task_ids: list[str] | None = None) -> dict[str, Any]:
    """离线对照：同一批任务跑 4 组策略，纯计算、无外部副作用。"""
    from evals.egaa_v3.dataset import tasks as dataset
    from evals.egaa_v3.evaluate import evaluate

    selected = dataset()
    if task_ids:
        wanted = set(task_ids)
        selected = [task for task in selected if task.id in wanted]
    report = evaluate()
    detail = [
        row for row in report["detail"] if row["task"] in {t.id for t in selected}
    ]
    rows = []
    for name in ("react", "egaa_v2", "v3_no_repair", "v3_full"):
        subset = [row for row in detail if row["policy"] == name]
        passed = len([row for row in subset if row["ok"]])
        rows.append(
            {
                "policy": name,
                "passed": passed,
                "total": len(subset),
                "stale": sum(len(row["stale"]) for row in subset),
                "repairs": sum(row["repairs"] for row in subset),
                "steps": sum(row["steps"] for row in subset),
            }
        )
    return {
        "recorded": True,
        "kind": "offline_simulation",
        "note": "确定性模拟，非真实模型、无外部副作用；不能当作生产评估",
        "tasks": [task.id for task in selected],
        "rows": rows,
    }
