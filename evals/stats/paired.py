"""配对统计：配对 bootstrap 置信区间 + McNemar 精确检验。

只处理「同一任务、两个系统」的 0/1 结果；不假设正态。
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any


def _by_id(rows: list[dict]) -> dict[str, bool]:
    return {str(row["id"]): bool(row.get("ok")) for row in rows}


def paired(
    a: dict[str, bool],
    b: dict[str, bool],
    *,
    n_boot: int = 5000,
    seed: int = 20261130,
) -> dict[str, Any]:
    ids = sorted(set(a) & set(b))
    if not ids:
        raise ValueError("两个结果没有共同任务")
    diffs = [int(b[i]) - int(a[i]) for i in ids]
    acc_a = sum(a[i] for i in ids) / len(ids)
    acc_b = sum(b[i] for i in ids) / len(ids)
    diff = acc_b - acc_a

    rng = random.Random(seed)
    boots = []
    for _ in range(n_boot):
        sample = [diffs[rng.randrange(len(diffs))] for _ in diffs]
        boots.append(sum(sample) / len(sample))
    boots.sort()
    lo = boots[int(0.025 * len(boots))]
    hi = boots[int(0.975 * len(boots)) - 1]

    b01 = len([i for i in ids if not a[i] and b[i]])
    b10 = len([i for i in ids if a[i] and not b[i]])
    n = b01 + b10
    if n == 0:
        p = 1.0
    else:
        tail = sum(math.comb(n, k) for k in range(0, min(b01, b10) + 1)) / (2**n)
        p = min(1.0, 2 * tail)

    return {
        "n": len(ids),
        "acc_a": acc_a,
        "acc_b": acc_b,
        "diff": diff,
        "ci95": [lo, hi],
        "discordant_a_only": b10,
        "discordant_b_only": b01,
        "mcnemar_p": p,
        "n_boot": n_boot,
    }


def load_results(path: Path) -> dict[str, bool]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return _by_id(data.get("results") or [])


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("a")
    parser.add_argument("b")
    args = parser.parse_args()
    result = paired(load_results(Path(args.a)), load_results(Path(args.b)))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
