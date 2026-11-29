"""离线重判：用已保存的 outputs 重算严格/宽松分，不调用模型。

现有 300 条结果文件没有 outputs，会明确拒绝而不是假装重判。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from evals.whalebench.judge import judge
from evals.whalebench_nl.normalize import judge_lenient


def _lookup(task_id: str):
    from evals.whalebench.dataset import tasks as pilot
    from evals.whalebench_nl.tasks import tasks as nl
    from evals.whalebench.build_splits import load_split

    for name in ("pilot_v1", "dev_v1", "test_v1", "hard_v1", "hard2_v1"):
        for task in load_split(name):
            if task.id == task_id:
                return task
    for task in list(pilot()) + list(nl()):
        if task.id == task_id:
            return task
    return None


def rejudge_rows(rows: list[dict]) -> dict[str, Any]:
    missing = [row.get("id") for row in rows if not row.get("outputs")]
    if missing:
        raise ValueError(f"结果缺少 outputs，无法离线重判：{missing[:3]}")
    strict = lenient = 0
    rows_out = []
    for row in rows:
        task = _lookup(str(row["id"]))
        if task is None:
            rows_out.append({"id": row["id"], "task": "unknown"})
            continue
        state = dict(row["outputs"])
        strict_ok = bool(judge(task, state)["ok"])
        lenient_ok = bool(judge_lenient(task, state)["ok"])
        strict += int(strict_ok)
        lenient += int(lenient_ok)
        rows_out.append(
            {"id": row["id"], "strict": strict_ok, "lenient": lenient_ok}
        )
    return {
        "n": len(rows),
        "strict": strict,
        "lenient": lenient,
        "rows": rows_out,
    }


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    args = parser.parse_args()
    data = json.loads(Path(args.path).read_text(encoding="utf-8"))
    result = rejudge_rows(data.get("results") or [])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
