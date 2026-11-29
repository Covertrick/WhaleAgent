"""WhaleBench Pilot 评测入口。

    python -m evals.whalebench.evaluate --model deepseek-flash --limit 20
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from evals.whalebench.dataset import tasks
from evals.whalebench.run import run_task


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="")
    parser.add_argument("--split", default="pilot", choices=("pilot", "dev", "test", "hard", "hard2"))
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--out", default="evals/whalebench/results")
    args = parser.parse_args()

    if args.model:
        import agent.config as config

        config.MODEL_NAME = args.model

    if args.split == "pilot":
        selected = tasks()[max(0, args.offset): max(0, args.offset) + max(1, args.limit)]
    else:
        from evals.whalebench.build_splits import load_split, verify_frozen

        if verify_frozen().get(f"{args.split}_v1") != "ok":
            raise SystemExit(f"{args.split}_v1 冻结文件校验失败，拒绝运行")
        selected = load_split(f"{args.split}_v1")[max(0, args.offset): max(0, args.offset) + max(1, args.limit)]
    results = []
    for task in selected:
        result = run_task(task)
        print(
            f"[{'PASS' if result.ok else 'FAIL'}] {task.id:<8} {task.category:<16} "
            f"rounds={result.rounds} tokens={result.tokens} {result.failures}"
        )
        results.append(
            {
                "id": result.id,
                "category": result.category,
                "ok": result.ok,
                "failures": result.failures,
                "rounds": result.rounds,
                "tokens": result.tokens,
                "elapsed_ms": result.elapsed_ms,
                "error": result.error,
                "outputs": result.outputs,
            }
        )

    passed = sum(1 for item in results if item["ok"])
    summary = {
        "model": args.model or "(config default)",
        "tasks": len(results),
        "passed": passed,
        "success_rate": passed / len(results) if results else 0.0,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "results": results,
    }
    out_dir = Path(__file__).resolve().parents[2] / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"_{args.offset}" if args.offset else ""
    name = f"{args.split}_{args.model or 'default'}_{len(results)}{suffix}.json".replace("/", "_")
    (out_dir / name).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n{passed}/{len(results)} passed -> {out_dir / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
