"""检索评测数据集 **v1（冻结基线）**。

这是 Adaptive Retrieval 之前的那版：8 个主题、24 篇文档、16 条查询，
每条查询只有 1 个相关文档。

保留它不是为了继续用，而是为了**可复现**：``evals/retrieval/evaluate``
会在 v1 上重跑 vector / hybrid / hybrid_rerank，确认旧结论没被新代码改坏。
v2 换了查询集合，两版数字不能直接横向比较。
"""

from __future__ import annotations

from .dataset import TOPICS


def build_corpus() -> list[dict]:
    docs: list[dict] = []
    for index, (title, text, _paraphrase) in enumerate(TOPICS):
        docs.append(
            {
                "id": f"d{index}_0",
                "title": title,
                "text": text,
                "topic": index,
                "primary": True,
            }
        )
        docs.append(
            {
                "id": f"d{index}_1",
                "title": title,
                "text": f"{title}的背景材料：与 {title} 相关的历史讨论。",
                "topic": index,
                "primary": False,
            }
        )
        docs.append(
            {
                "id": f"d{index}_2",
                "title": f"{title}（附录）",
                "text": f"{title}附录里列了流程与检查清单。",
                "topic": index,
                "primary": False,
            }
        )
    return docs


def build_queries() -> list[dict]:
    queries: list[dict] = []
    for index, (title, _text, paraphrase) in enumerate(TOPICS):
        queries.append(
            {
                "id": f"q{index}_kw",
                "query": title,
                "type": "keyword",
                "relevant": f"d{index}_0",
            }
        )
        queries.append(
            {
                "id": f"q{index}_pp",
                "query": paraphrase,
                "type": "paraphrase",
                "relevant": f"d{index}_0",
            }
        )
    return queries
