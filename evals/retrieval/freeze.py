"""冻结检索数据集 v2。

    python -m evals.retrieval.freeze
"""

from __future__ import annotations

from .dataset import freeze


def main() -> int:
    manifest = freeze()
    print(f"已冻结 v2：{manifest['corpus']} 篇文档，{manifest['queries']} 条查询")
    print(f"sha256: {manifest['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
