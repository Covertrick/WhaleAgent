"""列出 toolbench 的失败案例。

    python -m evals.toolbench.inspect
    python -m evals.toolbench.inspect state_aware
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
        print("先跑 python -m evals.toolbench.evaluate")
        return 1
    payload = json.loads(RESULTS.read_text(encoding="utf-8"))
    rows = [
        row
        for row in payload["rows"]
        if row["success"] < 1.0 and (not only or row["policy"] == only)
    ]
    if not rows:
        print("没有失败案例。")
        return 0
    print(f"{len(rows)} 条失败：\n")
    for row in rows:
        print(
            f"[{row['policy']}] {row['task']} ({row['category']}) "
            f"steps={row['steps']} failed={row['failed_calls']} "
            f"unsafe={row['unsafe_retries']} cost={row['cost']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
