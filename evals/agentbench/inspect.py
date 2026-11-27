"""列出 AgentBench 的失败案例。平均分不说明问题，失败样本才说明。

    python -m evals.agentbench.inspect
    python -m evals.agentbench.inspect state_engine
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results.json"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    only = args[0] if args else ""
    if not RESULTS.is_file():
        print("先跑 python -m evals.agentbench.evaluate")
        return 1
    payload = json.loads(RESULTS.read_text(encoding="utf-8"))
    rows = [
        row
        for row in payload["rows"]
        if row["task_completion"] < 1.0 and (not only or row["policy"] == only)
    ]
    if not rows:
        print("没有失败案例。")
        return 0
    print(f"{len(rows)} 条失败：\n")
    for row in rows:
        print(
            f"[{row['policy']}] {row['task']} ({row['category']}) "
            f"facts={row['fact_accuracy']:.0%} cons={row['constraint_satisfaction']:.0%} "
            f"conflict={row['conflict_resolution']:.0%}"
        )
        print(f"  返回：{json.dumps(row['answer_facts'], ensure_ascii=False)}")
        print(f"  约束：{row['answer_constraints']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
