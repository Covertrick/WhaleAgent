"""把 AgentBench 数据集冻结到磁盘。

    python -m evals.agentbench.freeze
"""

from __future__ import annotations

from .dataset import freeze


def main() -> int:
    manifest = freeze()
    print(f"已冻结 {manifest['tasks']} 条任务")
    print(f"categories: {', '.join(manifest['categories'])}")
    print(f"sha256: {manifest['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
