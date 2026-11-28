"""Task State Memory Engine：把多轮对话维护成「当前仍有效的状态」。

四层逻辑（不是四张表）：

- Working   —— 当前任务目标与进行中的槽位（``TaskState.goal`` / 最近更新的事实）
- Episodic  —— 每次 ingest 的原始事件（``TaskState.events``）
- Semantic  —— 稳定事实（``facts``，带 scope / 版本 / 来源轮次）
- Constraint—— 不可违反的约束（``constraints``，带极性）

核心不是「存更多记忆」，而是**在冲突、改口、分作用域时判断哪条仍然有效**：

1. 新事实落在同一 ``key@scope`` → 覆盖，旧值进 ``superseded``；
2. 裸事实（scope=default）遇到更具体的作用域（测试/本地）→ 把旧事实
   提升为 ``production``，而不是判成冲突（用户案例里的「数据库」拆分）；
3. 用户显式改口（说错了 / 更正）→ 覆盖并把旧值标 stale；
4. 约束不参与覆盖，只按极性累积。

抽取层是规则实现（离线可跑），可通过 ``extractor`` 注入模型版抽取；
状态的合并逻辑与抽取无关。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from agent.compaction.tokens import count_text

# —— 作用域 ——
SCOPE_WORDS = {
    "生产": "production",
    "线上": "production",
    "正式": "production",
    "测试": "test",
    "本地": "test",
    "开发": "test",
    "预发": "staging",
    "预发布": "staging",
    "灰度": "staging",
}
DEFAULT_SCOPE = "default"

# —— 实体词典：中文别名 → 稳定 key ——
KEY_ALIASES = {
    "数据库": "database",
    "db": "database",
    "框架": "framework",
    "语言": "language",
    "部署": "deploy",
    "上线": "deploy",
    "预算": "budget",
    "截止": "deadline",
    "截止时间": "deadline",
    "负责人": "owner",
    "检索": "retrieval",
    "模型": "model",
    "缓存": "cache",
    "队列": "queue",
    "部署环境": "environment",
}

# —— 句式 ——
CHANGE_VERBS = (
    "改成",
    "改为",
    "换成",
    "变为",
    "调整为",
    "改用",
    "迁移到",
    "替换为",
    "固定为",
    "需要",
    "要用",
    "使用",
    "采用",
    "用",
    "是",
)
RETAIN_MARKERS = ("还是", "仍然", "保持", "继续用", "不变", "依旧")
CORRECTION_MARKERS = ("说错了", "更正", "其实不是", "记错", "前面说的不对", "重新确认")
NEGATIVE_MARKERS = ("不要", "禁止", "不允许", "不准", "不能", "别用", "别再")
POSITIVE_MARKERS = ("必须", "只能", "务必", "一定要")
EPHEMERAL_MARKERS = ("这次", "临时", "本次", "先")
CONNECTIVES = ("但是", "不过", "另外", "而且", "所以", "因为")

_CLAUSE_SPLIT = re.compile(r"[，,。！？；;\n]")
_WS = re.compile(r"\s+")


def normalize_key(text: str) -> str:
    for alias, key in KEY_ALIASES.items():
        if alias in text:
            return key
    return ""


def detect_scope(text: str) -> str:
    for word, scope in SCOPE_WORDS.items():
        if word in text:
            return scope
    return DEFAULT_SCOPE


def _clean_value(raw: str) -> str:
    value = _WS.sub(" ", raw or "").strip()
    value = value.strip("，,。；;：: 、")
    for word in SCOPE_WORDS:
        if value.startswith(word):
            value = value[len(word) :].lstrip("的")
    return value[:40]


def _clauses(text: str) -> list[str]:
    return [s.strip() for s in _CLAUSE_SPLIT.split(text or "") if s.strip()]


@dataclass
class Claim:
    """一条被抽取出来的断言。"""

    kind: str  # fact | constraint
    key: str
    value: str
    scope: str = DEFAULT_SCOPE
    polarity: int = 1
    ephemeral: bool = False
    correction: bool = False


def _strip_markers(clause: str) -> str:
    """去掉连接词与保留标记，避免「还是」里的「是」被当成谓语。"""
    text = clause
    for marker in (*CONNECTIVES, *RETAIN_MARKERS):
        text = text.replace(marker, "")
    return text.strip()


def extract_claims(text: str, turn: int = 0, *, last_key: str = "") -> list[Claim]:
    """规则抽取：实体 + 作用域 + 变更/约束句式。

    按小句处理，并做一次**省略指代**：如果小句没有实体但有作用域或谓词，
    继承上一条被讨论的实体（「本地测试还是用 SQLite」→ database）。

    只处理「实体级」断言，自由文本约束留给模型抽取器；这样离线可复现，
    也不假装理解语义。
    """
    _ = turn
    claims: list[Claim] = []
    current_key = last_key
    saw_correction = any(m in (text or "") for m in CORRECTION_MARKERS)
    for clause in _clauses(text):
        key = normalize_key(clause)
        scope = detect_scope(clause)
        negative = any(m in clause for m in NEGATIVE_MARKERS)
        positive = any(m in clause for m in POSITIVE_MARKERS)
        correction = saw_correction
        ephemeral = any(m in clause for m in EPHEMERAL_MARKERS)

        stripped = _strip_markers(clause)
        value = _value_after_verb(stripped)
        if not key:
            # 省略指代：有作用域词或谓词时，挂到上一个实体上
            if not value or not current_key:
                continue
            if scope == DEFAULT_SCOPE and not any(v in clause for v in CHANGE_VERBS[:8]):
                continue
            key = current_key
        current_key = key

        if not value:
            continue

        if negative or positive:
            claims.append(
                Claim(
                    kind="constraint",
                    key=key,
                    value=value,
                    scope=scope,
                    polarity=-1 if negative else 1,
                    ephemeral=ephemeral,
                )
            )
            if positive and not ephemeral:
                claims.append(
                    Claim(kind="fact", key=key, value=value, scope=scope)
                )
            continue

        claims.append(
            Claim(
                kind="fact",
                key=key,
                value=value,
                scope=scope,
                ephemeral=ephemeral,
                correction=correction,
            )
        )
    return claims


def _value_after_verb(sentence: str) -> str:
    for verb in (*CHANGE_VERBS, "使用", "采用", "用", "是"):
        index = sentence.find(verb)
        if index < 0:
            continue
        tail = sentence[index + len(verb) :]
        tail = re.sub(r"^(还是|仍然|依旧|还是用|用)", "", tail)
        value = _clean_value(tail)
        if value:
            return value
    return ""


@dataclass
class FactSlot:
    key: str
    value: str
    scope: str = DEFAULT_SCOPE
    status: str = "active"  # active | superseded | stale
    turn: int = 0
    reason: str = ""

    @property
    def slot_id(self) -> str:
        return f"{self.key}@{self.scope}"


@dataclass
class ConstraintSlot:
    key: str
    value: str
    polarity: int
    scope: str = DEFAULT_SCOPE
    turn: int = 0
    status: str = "active"

    def as_tuple(self) -> tuple[str, str, int]:
        return (self.key, self.value, self.polarity)


@dataclass
class IngestResult:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    rescoped: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(
            self.added or self.updated or self.rescoped or self.superseded or self.constraints
        )


@dataclass
class TaskState:
    goal: str = ""
    turn: int = 0
    facts: dict[str, FactSlot] = field(default_factory=dict)
    constraints: list[ConstraintSlot] = field(default_factory=list)
    superseded: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)

    def active_facts(self) -> dict[str, str]:
        return {
            slot.slot_id: slot.value
            for slot in self.facts.values()
            if slot.status == "active"
        }

    def active_constraints(self) -> list[tuple[str, str, int]]:
        out: list[tuple[str, str, int]] = []
        for slot in self.constraints:
            if slot.status != "active":
                continue
            item = slot.as_tuple()
            if item not in out:
                out.append(item)
        return out


Extractor = Callable[[str, int], list[Claim]]


class TaskStateEngine:
    """状态机式的记忆合并器。抽取可注入，合并逻辑在这里。"""

    def __init__(self, *, extractor: Extractor | None = None) -> None:
        self.state = TaskState()
        self._extractor = extractor
        self._last_key = ""

    # —— 写入 ——
    def ingest(self, text: str, turn: int | None = None) -> IngestResult:
        if turn is None:
            turn = self.state.turn + 1
        self.state.turn = max(self.state.turn, turn)
        result = IngestResult()
        if not self.state.goal and text.strip():
            self.state.goal = text.strip()[:120]
        if self._extractor is not None:
            claims = self._extractor(text or "", turn)
        else:
            claims = extract_claims(text or "", turn, last_key=self._last_key)
        if claims:
            self._last_key = claims[-1].key
        self.state.events.append({"turn": turn, "text": (text or "")[:300], "claims": len(claims)})
        if not claims:
            return result
        for claim in claims:
            if claim.kind == "constraint":
                self._apply_constraint(claim, turn, result)
            else:
                self._apply_fact(claim, turn, result)
        return result

    def _apply_constraint(self, claim: Claim, turn: int, result: IngestResult) -> None:
        existing = [
            slot
            for slot in self.state.constraints
            if slot.status == "active"
            and slot.key == claim.key
            and slot.polarity == claim.polarity
        ]
        if claim.polarity > 0:
            # 正向约束（必须用 X）：同 key 的旧正向约束被替换
            for slot in existing:
                if slot.value != claim.value:
                    slot.status = "superseded"
                    self.state.superseded.append(
                        {
                            "kind": "constraint",
                            "key": slot.key,
                            "value": slot.value,
                            "reason": "constraint_change",
                            "turn": turn,
                        }
                    )
            if not any(slot.value == claim.value for slot in existing if slot.status == "active"):
                self.state.constraints.append(
                    ConstraintSlot(claim.key, claim.value, claim.polarity, claim.scope, turn)
                )
                result.constraints.append(f"+{claim.key}={claim.value}")
            return
        # 负向约束（不要用 X）：累积，不覆盖别的负向约束
        if any(slot.value == claim.value for slot in existing):
            return
        self.state.constraints.append(
            ConstraintSlot(claim.key, claim.value, claim.polarity, claim.scope, turn)
        )
        result.constraints.append(f"-{claim.key}={claim.value}")

    def _apply_fact(self, claim: Claim, turn: int, result: IngestResult) -> None:
        # 1) 更具体的作用域出现时，default 事实要让位，而不是并存
        if claim.scope != DEFAULT_SCOPE:
            for slot in list(self.state.facts.values()):
                if (
                    slot.key == claim.key
                    and slot.scope == DEFAULT_SCOPE
                    and slot.status == "active"
                ):
                    if claim.scope in ("test", "staging") and slot.value != claim.value:
                        # 测试/预发出现 → default 其实是生产值，提升为 production
                        self._rescale_default(slot, claim.scope, turn, result)
                    else:
                        # 生产（或同值）出现 → default 被更具体的作用域取代
                        slot.status = "superseded"
                        self.state.superseded.append(
                            {
                                "kind": "fact",
                                "key": slot.key,
                                "value": slot.value,
                                "scope": DEFAULT_SCOPE,
                                "to_scope": claim.scope,
                                "reason": "scope_refinement",
                                "turn": turn,
                            }
                        )
                        result.superseded.append(
                            f"{slot.slot_id}:{slot.value}"
                        )

        slot_id = f"{claim.key}@{claim.scope}"
        current = self.state.facts.get(slot_id)
        if current is not None and current.status == "active":
            if current.value == claim.value:
                current.turn = turn
                return
            # 2) 同槽位覆盖
            current.status = "superseded"
            self.state.superseded.append(
                {
                    "kind": "fact",
                    "key": current.key,
                    "value": current.value,
                    "scope": current.scope,
                    "reason": "correction" if claim.correction else "value_change",
                    "turn": turn,
                }
            )
            result.superseded.append(f"{slot_id}:{current.value}")
            new_slot = FactSlot(
                claim.key,
                claim.value,
                claim.scope,
                "active",
                turn,
                "correction" if claim.correction else "value_change",
            )
            self.state.facts[slot_id] = new_slot
            result.updated.append(slot_id)
            return

        self.state.facts[slot_id] = FactSlot(
            claim.key, claim.value, claim.scope, "active", turn
        )
        result.added.append(slot_id)

    def _rescale_default(
        self, slot: FactSlot, new_scope: str, turn: int, result: IngestResult
    ) -> None:
        """default 槽位被具体作用域挤压 → 提升为 production。"""
        target = "production" if new_scope in ("test", "staging") else DEFAULT_SCOPE
        if target == slot.scope:
            return
        old_id = slot.slot_id
        slot.scope = target
        self.state.facts.pop(old_id, None)
        self.state.facts[slot.slot_id] = slot
        self.state.superseded.append(
            {
                "kind": "fact",
                "key": slot.key,
                "value": slot.value,
                "scope": old_id.split("@")[-1],
                "to_scope": target,
                "reason": "scope_refinement",
                "turn": turn,
            }
        )
        result.rescoped.append(f"{old_id}->{slot.slot_id}")

    # —— 读取 ——
    def answer(self, question: str = "", *, budget_tokens: int = 600) -> dict:
        _ = question
        return {
            "facts": self.state.active_facts(),
            "constraints": self.state.active_constraints(),
            "context_tokens": count_text(self.render(budget_tokens=budget_tokens)),
        }

    def render(self, *, budget_tokens: int = 600) -> str:
        """按「约束优先、事实按新旧」拼出可塞进 prompt 的块。

        超预算时从最旧的事实开始丢，约束永不丢。
        """
        constraints = self.state.active_constraints()
        constraint_lines: list[str] = []
        if constraints:
            constraint_lines.append("不可违反：")
            constraint_lines.extend(
                f"- {'必须' if polarity > 0 else '禁止'} {key} = {value}"
                for key, value, polarity in constraints
            )
        active = sorted(
            (slot for slot in self.state.facts.values() if slot.status == "active"),
            key=lambda slot: slot.turn,
            reverse=True,
        )
        fact_lines = [
            f"- {slot.key}[{slot.scope}] = {slot.value}" for slot in active
        ]
        header = "当前有效事实：" if fact_lines else ""
        full = "\n".join([*constraint_lines, *([header] if header else []), *fact_lines])
        if count_text(full) <= budget_tokens:
            return full

        kept: list[str] = []
        for line in fact_lines:
            candidate = "\n".join(
                [*constraint_lines, *([header] if header else []), *kept, line]
            )
            if count_text(candidate) > budget_tokens:
                break
            kept.append(line)
        out = [*constraint_lines]
        if header:
            out.append(header)
        out.extend(kept)
        return "\n".join(out)
