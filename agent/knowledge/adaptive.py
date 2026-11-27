"""Adaptive Retrieval：按查询意图选通道、定预算、估置信度、必要时降级。

固定混合检索的问题不是「不够强」，而是**不分场景**：一条精确 ID 查询和
一句语义改写用同样的通道和同样多的召回，结果是把无关内容塞进上下文。

这里做四件事：

1. ``classify_query``：规则判定查询意图（exact_fact / semantic / constraint /
   history / default），可替换成模型分类；
2. ``strategy_for``：意图 → 通道组合、候选池、top-k；
3. ``confidence``：两路是否一致 + 头部分数间距，得到 0–1 置信度；
4. **降级**：置信度低于阈值时补上未启用的通道重新融合（fallback），
   而不是把低置信结果直接交给模型。

没有模型依赖，确定性，可离线评测。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent.knowledge.hybrid import Doc, FTSIndex, rerank, rrf_fuse

INTENTS = ("exact_fact", "semantic", "constraint", "history", "default")

_EXACT_PATTERNS = (
    re.compile(r"\d{4}-\d{2}-\d{2}"),
    re.compile(r"\d{1,2}:\d{2}"),
    re.compile(r"[A-Za-z_]{2,}\s*=\s*\w+"),
    re.compile(r"\.(?:md|py|json|txt|db|csv|log)\b"),
    re.compile(r"\b[A-Z]{2,}-\d+\b"),
)
_CONSTRAINT_WORDS = ("不要", "必须", "禁止", "排除", "不含", "除了", "不能")
_HISTORY_WORDS = ("上次", "之前", "历史", "当时", "过去", "曾经", "上一次")
_SEMANTIC_WORDS = ("怎么", "为什么", "如何", "吗", "哪些", "什么", "是否")

# 意图 → 通道与预算。top_k 定得比「必要时全量」小，省 token 靠这里；
# 但不能小于 3，否则两篇相关文档时 recall 会被人为压低。
STRATEGIES: dict[str, dict] = {
    "exact_fact": {"fts": True, "vector": False, "rerank": False, "top_k": 3, "candidates": 20},
    "semantic": {"fts": True, "vector": True, "rerank": True, "top_k": 5, "candidates": 30},
    "constraint": {"fts": True, "vector": True, "rerank": True, "top_k": 4, "candidates": 30},
    "history": {"fts": True, "vector": True, "rerank": False, "top_k": 5, "candidates": 30},
    "default": {"fts": True, "vector": True, "rerank": True, "top_k": 4, "candidates": 24},
}

CONFIDENCE_FLOOR = 0.45


def classify_query(query: str) -> str:
    text = (query or "").strip()
    if not text:
        return "default"
    if any(word in text for word in _CONSTRAINT_WORDS):
        return "constraint"
    if any(word in text for word in _HISTORY_WORDS):
        return "history"
    if any(pattern.search(text) for pattern in _EXACT_PATTERNS):
        return "exact_fact"
    if any(word in text for word in _SEMANTIC_WORDS):
        return "semantic"
    if len(text) <= 3:
        # 很短的词（「回滚」「预算」）更像精确查询，走 FTS 更快更准；
        # 4–8 字的中文短语（「预算审批流程」）语义成分更多，交给 default。
        return "exact_fact"
    if len(text) >= 12:
        return "semantic"
    return "default"


def strategy_for(intent: str) -> dict:
    return dict(STRATEGIES.get(intent, STRATEGIES["default"]))


@dataclass
class AdaptiveResult:
    ids: list[str]
    scores: dict[str, float] = field(default_factory=dict)
    intent: str = "default"
    strategy: dict = field(default_factory=dict)
    confidence: float = 0.0
    channels: list[str] = field(default_factory=list)
    fallback_used: bool = False
    candidates: int = 0


def _top(ranked: dict[str, float], limit: int) -> list[str]:
    return [
        doc_id
        for doc_id, _ in sorted(ranked.items(), key=lambda item: item[1], reverse=True)[:limit]
    ]


def _confidence(
    fts_ranking: list[str], vector_ranking: list[str], fused: list[tuple[str, float]]
) -> float:
    if not fused:
        return 0.0
    top_score = fused[0][1]
    second = fused[1][1] if len(fused) > 1 else 0.0
    margin = (top_score - second) / top_score if top_score > 0 else 0.0
    agreement = 1.0 if (
        fts_ranking
        and vector_ranking
        and fts_ranking[0] == vector_ranking[0]
    ) else 0.0
    return round(0.6 * agreement + 0.4 * min(1.0, margin * 4.0), 3)


def retrieve(
    query: str,
    docs: list[Doc],
    vector_scores: dict[str, float],
    *,
    intent: str | None = None,
    confidence_floor: float = CONFIDENCE_FLOOR,
) -> AdaptiveResult:
    """按意图检索；低置信度时补通道重融合一次。"""
    if not docs:
        return AdaptiveResult(ids=[], intent=intent or "default")
    chosen = intent or classify_query(query)
    strategy = strategy_for(chosen)
    by_id = {doc.id: doc for doc in docs}
    channels: list[str] = []

    fts_ranking: list[str] = []
    if strategy["fts"]:
        index = FTSIndex(docs)
        try:
            fts_ranking = [
                doc_id
                for doc_id, _ in index.search(query, limit=strategy["candidates"])
                if doc_id in by_id
            ]
        finally:
            index.close()
        if fts_ranking:
            channels.append("fts")

    vector_ranking: list[str] = []
    if strategy["vector"]:
        ordered = sorted(
            ((doc_id, score) for doc_id, score in vector_scores.items() if doc_id in by_id),
            key=lambda item: item[1],
            reverse=True,
        )
        vector_ranking = [doc_id for doc_id, _ in ordered[: strategy["candidates"]]]
        if vector_ranking:
            channels.append("vector")

    fused_map = rrf_fuse([fts_ranking, vector_ranking])
    fused = sorted(fused_map.items(), key=lambda item: item[1], reverse=True)
    confidence = _confidence(fts_ranking, vector_ranking, fused)

    # 降级：只开了一路、或两路不一致且置信度低时，补另一路
    fallback_used = False
    if confidence < confidence_floor and len(channels) < 2:
        if "vector" not in channels:
            ordered = sorted(
                ((doc_id, score) for doc_id, score in vector_scores.items() if doc_id in by_id),
                key=lambda item: item[1],
                reverse=True,
            )
            vector_ranking = [doc_id for doc_id, _ in ordered[: strategy["candidates"]]]
            if vector_ranking:
                channels.append("vector")
                fallback_used = True
        if "fts" not in channels:
            index = FTSIndex(docs)
            try:
                fts_ranking = [
                    doc_id
                    for doc_id, _ in index.search(query, limit=strategy["candidates"])
                    if doc_id in by_id
                ]
            finally:
                index.close()
            if fts_ranking:
                channels.append("fts")
                fallback_used = True
        if fallback_used:
            fused_map = rrf_fuse([fts_ranking, vector_ranking])
            fused = sorted(fused_map.items(), key=lambda item: item[1], reverse=True)
            confidence = _confidence(fts_ranking, vector_ranking, fused)

    if not fused:
        return AdaptiveResult(
            ids=[],
            intent=chosen,
            strategy=strategy,
            confidence=0.0,
            channels=channels,
            fallback_used=fallback_used,
        )

    top_k = int(strategy["top_k"])
    if strategy["rerank"]:
        pool = [by_id[doc_id] for doc_id, _ in fused[: max(20, top_k)]]
        ranked = rerank(query, pool)
        if ranked:
            ids = [doc_id for doc_id, _ in ranked[:top_k]]
            scores = dict(ranked[:top_k])
            return AdaptiveResult(
                ids=ids,
                scores=scores,
                intent=chosen,
                strategy=strategy,
                confidence=confidence,
                channels=channels,
                fallback_used=fallback_used,
                candidates=len(fused),
            )

    ids = [doc_id for doc_id, _ in fused[:top_k]]
    return AdaptiveResult(
        ids=ids,
        scores={doc_id: score for doc_id, score in fused[:top_k]},
        intent=chosen,
        strategy=strategy,
        confidence=confidence,
        channels=channels,
        fallback_used=fallback_used,
        candidates=len(fused),
    )
