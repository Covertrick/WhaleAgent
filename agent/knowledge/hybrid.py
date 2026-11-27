"""混合检索：FTS5(trigram) + 向量 + RRF，可选词法 rerank。

为什么是这几步：

- 纯向量在中英混排、专有名词、ID/时间这类**字面匹配**上很弱；
- 纯关键词（FTS）在改写、同义表达上很弱；
- RRF 只融合**排名**，不需要把两路分数归一化，因此安全；
- rerank 用字面覆盖率重排前 N 个候选，是「便宜的两阶段」而不是交叉编码器。

没有模型依赖：FTS5 是 SQLite 内置，rerank 是确定性打分。
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field

RETRIEVAL_MODES = ("vector", "hybrid", "hybrid_rerank", "adaptive")


def retrieval_mode() -> str:
    """QQ_RETRIEVAL=vector | hybrid | hybrid_rerank | adaptive（默认 hybrid）。"""
    raw = (os.getenv("QQ_RETRIEVAL") or "hybrid").strip().lower()
    return raw if raw in RETRIEVAL_MODES else "hybrid"


@dataclass
class Doc:
    id: str
    text: str
    title: str = ""
    metadata: dict = field(default_factory=dict)

    @property
    def haystack(self) -> str:
        return f"{self.title}\n{self.text}".strip()


def fts5_trigram_available() -> bool:
    try:
        conn = sqlite3.connect(":memory:")
        conn.execute(
            "CREATE VIRTUAL TABLE probe USING fts5(x, tokenize='trigram')"
        )
        conn.close()
        return True
    except sqlite3.Error:
        return False


class FTSIndex:
    """内存 FTS5 索引。trigram 对中文友好，不需要分词器。"""

    def __init__(self, docs: list[Doc] | None = None) -> None:
        self._conn = sqlite3.connect(":memory:")
        self._conn.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(doc_id UNINDEXED, body, tokenize='trigram')"
        )
        for doc in docs or []:
            self.add(doc)

    def add(self, doc: Doc) -> None:
        self._conn.execute(
            "INSERT INTO docs(doc_id, body) VALUES (?, ?)",
            (doc.id, doc.haystack),
        )

    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error:
            pass

    def search(self, query: str, *, limit: int = 50) -> list[tuple[str, float]]:
        """按相关度降序返回 (doc_id, 分数)。

        trigram 只索引 3 字以上的片段，中文两字词（「回滚」「上线」）会匹配不到，
        所以短查询退化成一次子串扫描，按出现次数排序。
        """
        text = (query or "").strip()
        if not text:
            return []
        if len(text) < 3:
            try:
                rows = self._conn.execute("SELECT doc_id, body FROM docs").fetchall()
            except sqlite3.Error:
                return []
            hits = [
                (str(doc_id), float(str(body).count(text)))
                for doc_id, body in rows
                if text in str(body)
            ]
            hits.sort(key=lambda item: item[1], reverse=True)
            return hits[:limit]
        try:
            rows = self._conn.execute(
                "SELECT doc_id, bm25(docs) AS score FROM docs "
                "WHERE docs MATCH ? ORDER BY score LIMIT ?",
                (text, int(limit)),
            ).fetchall()
        except sqlite3.Error:
            return []
        return [(str(row[0]), -float(row[1])) for row in rows]


def rrf_fuse(
    rankings: list[list[str]],
    *,
    k: int = 60,
    weights: list[float] | None = None,
) -> dict[str, float]:
    """Reciprocal Rank Fusion：score = Σ w_i / (k + rank_i)。"""
    scores: dict[str, float] = {}
    for index, ranking in enumerate(rankings):
        weight = 1.0 if weights is None else float(weights[index])
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + weight / (k + rank)
    return scores


def _bigrams(text: str) -> set[str]:
    clean = "".join(ch for ch in text if not ch.isspace())
    if len(clean) < 2:
        return {clean} if clean else set()
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


def lexical_score(query: str, doc: Doc) -> float:
    """字面覆盖率 + 整串命中 + 标题命中。确定性，不需要模型。"""
    q = _bigrams(query)
    if not q:
        return 0.0
    hay = _bigrams(doc.haystack)
    overlap = len(q & hay) / len(q)
    exact = 1.0 if query and query in doc.haystack else 0.0
    title = 1.0 if query and query in doc.title else 0.0
    return 0.55 * overlap + 0.3 * exact + 0.15 * title


def rerank(query: str, docs: list[Doc], *, top_n: int = 20) -> list[tuple[str, float]]:
    scored = [(doc.id, lexical_score(query, doc)) for doc in docs[:top_n]]
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored


def hybrid_rank(
    query: str,
    docs: list[Doc],
    vector_scores: dict[str, float],
    *,
    top_k: int = 5,
    use_rerank: bool = True,
    rrf_k: int = 60,
    rerank_pool: int = 20,
) -> list[tuple[str, float]]:
    """向量 + FTS + RRF，可选 rerank。返回 (doc_id, 分数)。"""
    if not docs:
        return []
    by_id = {doc.id: doc for doc in docs}
    vector_ranking = [
        doc_id
        for doc_id, _score in sorted(
            ((doc_id, score) for doc_id, score in vector_scores.items() if doc_id in by_id),
            key=lambda item: item[1],
            reverse=True,
        )
    ]
    fts = FTSIndex(docs)
    try:
        fts_hits = fts.search(query, limit=max(top_k * 6, 30))
    finally:
        fts.close()
    fts_ranking = [doc_id for doc_id, _score in fts_hits if doc_id in by_id]

    fused = rrf_fuse([vector_ranking, fts_ranking], k=rrf_k)
    if not fused:
        return []
    ordered = sorted(fused.items(), key=lambda item: item[1], reverse=True)
    if not use_rerank:
        return ordered[:top_k]

    pool = [by_id[doc_id] for doc_id, _ in ordered[: max(rerank_pool, top_k)]]
    ranked = rerank(query, pool)
    # rerank 只重排池子；最终分数用 rerank 分，并保留 RRF 顺序做兜底
    if not ranked:
        return ordered[:top_k]
    return ranked[:top_k]
