"""Task-aware Context Optimizer：在 token 预算内按价值选消息，而不是整段替换。

和「超阈值就摘要」的区别：

- 摘要会**均匀地丢信息**；这里按块打分，显式决定留哪几块、丢哪几块；
- 工具调用与其结果**成组**，不会被切开；
- 约束/失败记录/带时间戳或路径的事实加权，闲聊与重复附录降权；
- 预算约束下按价值选择，最后按原始顺序还原。

评分公式是**待验证的设计假设**，不是已证明的结论：

    priority = 0.45 * relevance + 0.30 * importance + 0.25 * recency

先按 ``priority`` 降序取块，同分时用 ``priority / tokens ** 0.6`` 打破平手。
（早期版本直接按密度贪心，结果「便宜但无关」的短句会挤掉高价值的工具结果，
``tests/compaction/test_optimizer.py`` 里保留了这条回归用例。）

``evals/compaction`` 会在相同预算下把它和 legacy / structured 对比。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent.compaction.tokens import count_messages, count_text

_IMPORTANT_PATTERNS = (
    re.compile(r"必须|禁止|不要|不允许|只能|务必"),
    re.compile(r"UNKNOWN|Error|失败|回执"),
    re.compile(r"\d{4}-\d{2}-\d{2}"),
    re.compile(r"\b\w+\s*=\s*\w+"),
    re.compile(r"\.(?:md|py|json|txt|db)\b"),
    re.compile(r"截止|负责人|operation_id"),
)

W_RELEVANCE = 0.55
W_IMPORTANCE = 0.30
W_RECENCY = 0.15
DENSITY_EXP = 0.6
# 低于最高优先级这个比例的块直接不选：预算大时也不要把噪声塞满上下文
MIN_PRIORITY_RATIO = 0.5


def _bigrams(text: str) -> set[str]:
    clean = "".join(ch for ch in (text or "") if not ch.isspace())
    if len(clean) < 2:
        return {clean} if clean else set()
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


@dataclass
class Block:
    order: int
    kind: str
    messages: list[dict]
    tokens: int
    text: str = ""
    turn: int = 0
    pinned: bool = False
    features: dict = field(default_factory=dict)
    priority: float = 0.0

    @property
    def density(self) -> float:
        return self.priority / (max(1, self.tokens) ** DENSITY_EXP)


def build_blocks(messages: list) -> list[Block]:
    """把 messages 切成块：assistant(tool_calls) + 后续 tool 结果合成一组。"""
    blocks: list[Block] = []
    turn = 0
    index = 0
    while index < len(messages):
        message = messages[index]
        role = str(message.get("role") or "user")
        if role == "tool":
            # 孤立的 tool 结果（上游缺 assistant）单独成块，避免被静默丢弃
            blocks.append(
                Block(
                    order=len(blocks),
                    kind="tool",
                    messages=[message],
                    tokens=count_messages([message]),
                    text=str(message.get("content") or ""),
                    turn=turn,
                )
            )
            index += 1
            continue
        if role == "assistant" and message.get("tool_calls"):
            group = [message]
            cursor = index + 1
            while cursor < len(messages) and messages[cursor].get("role") == "tool":
                group.append(messages[cursor])
                cursor += 1
            turn += 1
            blocks.append(
                Block(
                    order=len(blocks),
                    kind="tool_group",
                    messages=group,
                    tokens=count_messages(group),
                    text=" ".join(str(m.get("content") or "") for m in group),
                    turn=turn,
                )
            )
            index = cursor
            continue
        turn += 1
        blocks.append(
            Block(
                order=len(blocks),
                kind=role,
                messages=[message],
                tokens=count_messages([message]),
                text=str(message.get("content") or ""),
                turn=turn,
                pinned=role == "system",
            )
        )
        index += 1
    return blocks


def score_block(block: Block, *, task_terms: set[str], max_turn: int) -> Block:
    haystack = block.text or ""
    grams = _bigrams(haystack)
    relevance = (
        len(task_terms & grams) / len(task_terms) if task_terms else 0.0
    )
    hits = sum(1 for pattern in _IMPORTANT_PATTERNS if pattern.search(haystack))
    importance = min(1.0, hits / 3.0)
    recency = (block.turn / max_turn) if max_turn else 0.0
    block.features = {
        "relevance": round(relevance, 4),
        "importance": round(importance, 4),
        "recency": round(recency, 4),
    }
    block.priority = round(
        W_RELEVANCE * relevance + W_IMPORTANCE * importance + W_RECENCY * recency, 6
    )
    return block


def select(blocks: list[Block], budget_tokens: int) -> list[Block]:
    """pinned 先放，其余按优先级降序填满预算，最后按原序还原。

    优先级优先、密度只做同分排序：先按密度贪心会让便宜的闲聊挤掉
    高价值但稍长的工具结果。
    """
    chosen: list[Block] = [block for block in blocks if block.pinned]
    used = sum(block.tokens for block in chosen)
    candidates = [b for b in blocks if not b.pinned]
    top_priority = max((b.priority for b in candidates), default=0.0)
    floor = top_priority * MIN_PRIORITY_RATIO if top_priority > 0 else 0.0
    for block in sorted(
        candidates,
        key=lambda b: (b.priority, b.density),
        reverse=True,
    ):
        if block.priority < floor:
            continue
        if used + block.tokens > budget_tokens:
            continue
        chosen.append(block)
        used += block.tokens
    return sorted(chosen, key=lambda block: block.order)


def optimize(
    messages: list, *, task_text: str, budget_tokens: int
) -> list[dict]:
    """返回预算内选中的 messages（按原始顺序）。"""
    if not messages:
        return []
    blocks = build_blocks(messages)
    max_turn = max((block.turn for block in blocks), default=1)
    task_terms = _bigrams(task_text)
    for block in blocks:
        score_block(block, task_terms=task_terms, max_turn=max_turn)
    kept = select(blocks, budget_tokens)
    out: list[dict] = []
    for block in kept:
        out.extend(block.messages)
    return out


def explain(messages: list, *, task_text: str, budget_tokens: int) -> list[dict]:
    """给控制台/调试用：每块的分数与去留。"""
    blocks = build_blocks(messages)
    max_turn = max((block.turn for block in blocks), default=1)
    task_terms = _bigrams(task_text)
    for block in blocks:
        score_block(block, task_terms=task_terms, max_turn=max_turn)
    kept = {block.order for block in select(blocks, budget_tokens)}
    return [
        {
            "order": block.order,
            "kind": block.kind,
            "turn": block.turn,
            "tokens": block.tokens,
            "priority": block.priority,
            "density": round(block.density, 6),
            "kept": block.order in kept,
            "pinned": block.pinned,
            **block.features,
        }
        for block in blocks
    ]
