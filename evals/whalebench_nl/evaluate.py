"""自然语言任务集评测入口（真实模型）。"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from evals.whalebench.run import run_task
from evals.whalebench_nl.tasks import tasks


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="")
    parser.add_argument("--judge", default="strict", choices=("strict", "normalized", "lenient"))
    args = parser.parse_args()
    if args.model:
        import agent.config as config

        config.MODEL_NAME = args.model
    results = []
    for task in tasks():
        result = run_task(task, judge_mode=args.judge)
        print(
            f"[{'PASS' if result.ok else 'FAIL'}] {task.id:<16} rounds={result.rounds} "
            f"tokens={result.tokens} {result.failures}"
        )
        results.append(
            {
                "id": result.id,
                "category": result.category,
                "ok": result.ok,
                "failures": result.failures,
                "rounds": result.rounds,
                "tokens": result.tokens,
            }
        )
    passed = sum(1 for item in results if item["ok"])
    summary = {
        "model": args.model or "(config default)",
        "suite": "whalebench_nl",
        "judge": args.judge,
        "tasks": len(results),
        "passed": passed,
        "success_rate": passed / len(results) if results else 0.0,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "results": results,
    }
    out = Path(__file__).resolve().parents[2] / "evals" / "whalebench_nl" / "results"
    out.mkdir(parents=True, exist_ok=True)
    suffix = "_" + args.judge if args.judge != "strict" else ""
    name = f"nl_{args.model or 'default'}_{len(results)}{suffix}.json"
    (out / name).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{passed}/{len(results)} -> {out / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
