"""AgentBench 基线策略。

所有策略**共用同一个规则抽取器**，差别只在状态管理方式：

- ``full_history``   全量历史 + 「最后一次提到即生效」，不看作用域
- ``vector_memory``  向量检索 top-k 轮次 + 同上
- ``hybrid_memory``  FTS + 向量 RRF top-k + 同上
- ``structured``     按 key@scope 存，但不做默认作用域提升
- ``state_engine``   完整状态机（scope 提升、覆盖、约束、预算内渲染）

这样对比出来的差异，才是「状态管理算法」带来的，而不是抽取器差异。
"""

from __future__ import annotations

from typing import Any

from agent.compaction.tokens import count_text
from agent.embedding import cosine, get_embedder
from agent.memory.state_engine import Claim, TaskStateEngine, extract_claims

_EMB = None


def _embedder():
    global _EMB
    if _EMB is None:
        _EMB = get_embedder()
    return _EMB


def extract_sequence(texts: list[str]) -> list[Claim]:
    """按顺序抽取，维护省略指代的 last_key——所有策略公平享有。"""
    claims: list[Claim] = []
    last_key = ""
    for index, text in enumerate(texts, start=1):
        got = extract_claims(text, index, last_key=last_key)
        if got:
            last_key = got[-1].key
        claims.extend(got)
    return claims


def _flat_last_wins(claims: list[Claim]) -> dict[str, str]:
    """不看作用域的策略：所有事实都落在 default 槽位。"""
    from agent.memory.state_engine import DEFAULT_SCOPE

    facts: dict[str, str] = {}
    for claim in claims:
        if claim.kind == "fact":
            facts[f"{claim.key}@{DEFAULT_SCOPE}"] = claim.value
    return facts


def _constraint_tuples(claims: list[Claim]) -> list[tuple[str, str, int]]:
    out: list[tuple[str, str, int]] = []
    for claim in claims:
        if claim.kind != "constraint":
            continue
        item = (claim.key, claim.value, claim.polarity)
        if item not in out:
            out.append(item)
    return out


class Policy:
    name = "base"

    def __init__(self) -> None:
        self.turns: list[str] = []

    def observe(self, text: str, turn: int) -> None:
        self.turns.append(text)

    def answer(self, question: str, turn: int) -> dict[str, Any]:
        raise NotImplementedError

    # 子类复用
    def _pack(self, texts: list[str], claims: list[Claim]) -> dict[str, Any]:
        return {
            "facts": _flat_last_wins(claims),
            "constraints": _constraint_tuples(claims),
            "context_tokens": count_text("\n".join(texts)),
        }


class FullHistoryPolicy(Policy):
    name = "full_history"

    def answer(self, question: str, turn: int) -> dict[str, Any]:
        claims = extract_sequence(self.turns)
        return self._pack(self.turns, claims)


class _RetrievalPolicy(Policy):
    top_k = 3
    mode = "vector"

    def _rank(self, question: str) -> list[int]:
        raise NotImplementedError

    def answer(self, question: str, turn: int) -> dict[str, Any]:
        order = self._rank(question)[: self.top_k]
        picked = [self.turns[i] for i in order]
        claims = extract_sequence(picked)
        return self._pack(picked, claims)


class VectorMemoryPolicy(_RetrievalPolicy):
    name = "vector_memory"

    def _rank(self, question: str) -> list[int]:
        embedder = _embedder()
        query = embedder.embed(question)
        scored = [
            (index, cosine(query, embedder.embed(text)))
            for index, text in enumerate(self.turns)
        ]
        scored.sort(key=lambda item: item[1], reverse=True)
        return [index for index, _ in scored]


class HybridMemoryPolicy(_RetrievalPolicy):
    name = "hybrid_memory"

    def _rank(self, question: str) -> list[int]:
        from agent.knowledge.hybrid import Doc, FTSIndex, rrf_fuse

        embedder = _embedder()
        query = embedder.embed(question)
        vector_order = [
            index
            for index, _ in sorted(
                (
                    (index, cosine(query, embedder.embed(text)))
                    for index, text in enumerate(self.turns)
                ),
                key=lambda item: item[1],
                reverse=True,
            )
        ]
        docs = [Doc(id=str(i), text=text) for i, text in enumerate(self.turns)]
        index = FTSIndex(docs)
        try:
            fts_order = [
                int(doc_id)
                for doc_id, _score in index.search(question, limit=max(10, len(docs)))
            ]
        finally:
            index.close()
        fused = rrf_fuse(
            [[str(i) for i in vector_order], [str(i) for i in fts_order]]
        )
        return [int(doc_id) for doc_id, _ in sorted(fused.items(), key=lambda x: x[1], reverse=True)]


class StructuredMemoryPolicy(Policy):
    """按 key@scope 存，但**不做**默认作用域提升，也不记录 stale。"""

    name = "structured"

    def answer(self, question: str, turn: int) -> dict[str, Any]:
        claims = extract_sequence(self.turns)
        facts: dict[str, str] = {}
        for claim in claims:
            if claim.kind == "fact":
                facts[f"{claim.key}@{claim.scope}"] = claim.value
        return {
            "facts": facts,
            "constraints": _constraint_tuples(claims),
            "context_tokens": count_text(self.engine_render(facts, claims)),
        }

    @staticmethod
    def engine_render(facts: dict[str, str], claims: list[Claim]) -> str:
        lines = [f"{k} = {v}" for k, v in facts.items()]
        lines.extend(f"{k}{'必须' if p > 0 else '禁止'}={v}" for k, v, p in _constraint_tuples(claims))
        return "\n".join(lines)


class StateEnginePolicy(Policy):
    name = "state_engine"

    engine_cls = TaskStateEngine

    def __init__(self) -> None:
        super().__init__()
        self.engine = self.engine_cls()

    def observe(self, text: str, turn: int) -> None:
        super().observe(text, turn)
        self.engine.ingest(text, turn)

    def answer(self, question: str, turn: int) -> dict[str, Any]:
        return self.engine.answer(question)


# —— 消融：分别关掉一条状态规则，看是哪一条在起作用 ——


class _NoScopeEngine(TaskStateEngine):
    """关掉「默认作用域被具体作用域挤压时提升为 production」。"""

    def _rescale_default(self, slot, new_scope, turn, result):  # type: ignore[override]
        return


class _NoSupersedeEngine(TaskStateEngine):
    """关掉覆盖：同槽位保留第一次的值。"""

    def _apply_fact(self, claim, turn, result):  # type: ignore[override]
        slot_id = f"{claim.key}@{claim.scope}"
        if slot_id in self.state.facts and self.state.facts[slot_id].status == "active":
            return
        super()._apply_fact(claim, turn, result)


class _NoConstraintEngine(TaskStateEngine):
    """关掉约束记忆：不累积任何不可违反约束。"""

    def _apply_constraint(self, claim, turn, result):  # type: ignore[override]
        return


class NoScopePolicy(StateEnginePolicy):
    name = "ablate_scope"
    engine_cls = _NoScopeEngine


class NoSupersedePolicy(StateEnginePolicy):
    name = "ablate_supersede"
    engine_cls = _NoSupersedeEngine


class NoConstraintPolicy(StateEnginePolicy):
    name = "ablate_constraint"
    engine_cls = _NoConstraintEngine


def all_policies() -> list[Policy]:
    return [factory() for factory in POLICY_FACTORIES]


POLICY_FACTORIES = [
    FullHistoryPolicy,
    VectorMemoryPolicy,
    HybridMemoryPolicy,
    StructuredMemoryPolicy,
    StateEnginePolicy,
]

# 只用于消融报告，不进主表
ABLATION_FACTORIES = [StateEnginePolicy, NoScopePolicy, NoSupersedePolicy, NoConstraintPolicy]
