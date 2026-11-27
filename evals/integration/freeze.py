"""冻结 IntegrationBench v1。

    python -m evals.integration.freeze
"""

from __future__ import annotations

from .dataset import freeze


def main() -> int:
    manifest = freeze()
    print(f"已冻结 {manifest['tasks']} 条端到端任务")
    print(f"categories: {', '.join(manifest['categories'])}")
    print(f"sha256: {manifest['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
