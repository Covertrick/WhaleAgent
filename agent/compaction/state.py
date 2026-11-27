"""结构化压缩状态：把「目标 / 约束 / 决定 / 产出 / 未完成」抽成字段。

比自由文本摘要多两件事：

1. ``constraints`` 是**不可压缩槽位**——压缩时原样保留，不进摘要模型；
2. 其余字段有固定 schema，可以校验、可以逐项比对，因此压缩效果可量化
   （见 ``evals/compaction``）。

抽取默认用规则（离线可用），也可以通过 ``extract_state_llm`` 接模型，
失败自动回退规则。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from agent.compaction.tokens import count_text

# 用户明确写下的约束信号。只用用户消息，助手自己说的不算约束。
CONSTRAINT_MARKERS = (
    "不要",
    "别",
    "禁止",
    "严禁",
    "不允许",
    "不准",
    "必须",
    "只能",
    "只用",
    "务必",
    "记得",
    "一定要",
    "唯一",
    "保留",
    "不能",
)

STATE_MARKER = "[[COMPACT_STATE]]"

_OPEN_QUOTES = "「『“\""
_CLOSE_QUOTES = "」』”\""
_BREAKS = "。！？；\n"
_PATH = re.compile(r"[\w./\\-]+\.(?:md|py|json|txt|db|yaml|yml|csv|log)")
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?")
_KV = re.compile(r"\b[a-z_]{3,20}=[A-Za-z0-9_\-]{2,40}")
# 「被记录下来的观察」这类通用信号：没有时间戳/路径也要进事实槽位
_FACT_CUE = re.compile(r"观测记录|已核对|结论[:：]|确认[:：]")
_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub(" ", str(text or "")).strip()


def _sentences(text: str, *, keep_delim: bool = False) -> list[str]:
    """按句号/分号/换行分句，但不切开「」和引号内部的内容。

    否则「索引：已勾选。」这种被引用的原话会被拆成两半，
    约束抽取就丢字，后面的保留率也会误判。

    ``keep_delim=True`` 时把句末标点留在句子里——约束要按用户原话保留。
    """
    out: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text or "":
        if ch in _OPEN_QUOTES:
            depth += 1
        elif ch in _CLOSE_QUOTES:
            depth = max(0, depth - 1)
        if ch in _BREAKS and depth == 0:
            if keep_delim and ch != "\n":
                buf.append(ch)
            piece = "".join(buf).strip()
            if piece:
                out.append(piece)
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


@dataclass
class CompressionState:
    goal: str = ""
    constraints: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    open_items: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict | None) -> "CompressionState":
        raw = raw or {}
        return cls(
            goal=_norm(raw.get("goal") or "")[:300],
            constraints=_clean_list(raw.get("constraints")),
            decisions=_clean_list(raw.get("decisions")),
            artifacts=_clean_list(raw.get("artifacts")),
            open_items=_clean_list(raw.get("open_items")),
            facts=_clean_list(raw.get("facts")),
        )

    def merge(self, other: "CompressionState") -> "CompressionState":
        """新状态覆盖目标，列表按「旧在前、去重」合并。"""
        return CompressionState(
            goal=other.goal or self.goal,
            constraints=_dedupe([*self.constraints, *other.constraints]),
            decisions=_dedupe([*self.decisions, *other.decisions]),
            artifacts=_dedupe([*self.artifacts, *other.artifacts]),
            open_items=_dedupe([*self.open_items, *other.open_items]),
            facts=_dedupe([*self.facts, *other.facts]),
        )

    def _sections(
        self, *, per_section: int = 12, constraint_limit: int = 24
    ) -> list[list[str]]:
        sections: list[list[str]] = []
        if self.goal:
            sections.append([f"目标：{self.goal}"])
        if self.constraints:
            sections.append(
                ["不可改写约束（必须继续遵守）："]
                + [f"- {item}" for item in self.constraints[:constraint_limit]]
            )
        if self.decisions:
            sections.append(
                ["已做决定："] + [f"- {item}" for item in self.decisions[:per_section]]
            )
        if self.artifacts:
            sections.append(
                ["涉及文件/产出："]
                + [f"- {item}" for item in self.artifacts[:per_section]]
            )
        if self.open_items:
            sections.append(
                ["未完成："] + [f"- {item}" for item in self.open_items[:per_section]]
            )
        if self.facts:
            sections.append(
                ["仍有效的事实："]
                + [f"- {item}" for item in self.facts[:per_section]]
            )
        return sections

    def render(
        self,
        *,
        per_section: int = 12,
        constraint_limit: int = 24,
        budget_tokens: int | None = None,
    ) -> str:
        """拼成 prompt 块；给预算时按「约束优先」裁剪。"""
        sections = self._sections(
            per_section=per_section, constraint_limit=constraint_limit
        )
        if not sections:
            return ""
        full = "\n".join(line for section in sections for line in section)
        if budget_tokens is None or count_text(full) <= budget_tokens:
            return full
        kept: list[str] = []
        for index, section in enumerate(sections):
            candidate = "\n".join([*kept, *section])
            # 目标与约束是前两段，永不因预算裁剪
            if index > 1 and count_text(candidate) > budget_tokens:
                continue
            kept.extend(section)
        return "\n".join(kept)

    def to_block(
        self,
        *,
        per_section: int = 12,
        constraint_limit: int = 24,
        budget_tokens: int | None = None,
    ) -> str:
        body = self.render(
            per_section=per_section,
            constraint_limit=constraint_limit,
            budget_tokens=budget_tokens,
        )
        if not body:
            return ""
        return f"{STATE_MARKER}\n{body}"


def _clean_list(value) -> list[str]:
    out: list[str] = []
    for item in value or []:
        text = _norm(item)[:200]
        if text and text not in out:
            out.append(text)
    return out[:24]


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out[:24]


def extract_constraints(messages: list, *, limit: int = 16) -> list[str]:
    """只从用户消息里抽约束，按出现顺序去重。"""
    found: list[str] = []
    for message in messages or []:
        if message.get("role") != "user":
            continue
        for sentence in _sentences(str(message.get("content") or ""), keep_delim=True):
            if len(sentence) > 160:
                sentence = sentence[:160]
            if any(marker in sentence for marker in CONSTRAINT_MARKERS):
                if sentence not in found:
                    found.append(sentence)
    return found[:limit]


def extract_artifacts(messages: list, *, limit: int = 12) -> list[str]:
    found: list[str] = []
    for message in messages or []:
        for path in _PATH.findall(str(message.get("content") or "")):
            if path not in found:
                found.append(path)
    return found[:limit]


def extract_facts(messages: list, *, limit: int = 12) -> list[str]:
    """带时间戳/路径/键值对的行，视为后面还要用的事实。

    只从工具结果与助手回复里取——用户消息里的约束另有槽位。
    """
    found: list[str] = []
    for message in messages or []:
        if message.get("role") not in ("tool", "assistant"):
            continue
        for sentence in _sentences(str(message.get("content") or "")):
            if (
                _ISO.search(sentence)
                or _KV.search(sentence)
                or _PATH.search(sentence)
                or _FACT_CUE.search(sentence)
            ):
                item = sentence[:160]
                if item not in found:
                    found.append(item)
    return found[:limit]


def extract_goal(messages: list, request: str = "") -> str:
    if request:
        return _norm(request)[:200]
    for message in messages or []:
        if message.get("role") == "user":
            return _norm(message.get("content"))[:200]
    return ""


def extract_open_items(messages: list, *, limit: int = 8) -> list[str]:
    found: list[str] = []
    for message in messages or []:
        if message.get("role") != "assistant":
            continue
        for sentence in _sentences(str(message.get("content") or "")):
            if sentence.startswith(("TODO", "待办", "还没", "未完成", "剩下")):
                if sentence not in found:
                    found.append(sentence[:160])
    return found[:limit]


def extract_state(messages: list, *, request: str = "") -> CompressionState:
    """规则抽取。不调用模型，结果确定，可用于离线对比。"""
    return CompressionState(
        goal=extract_goal(messages, request),
        constraints=extract_constraints(messages),
        artifacts=extract_artifacts(messages),
        open_items=extract_open_items(messages),
        facts=extract_facts(messages),
    )


_SCHEMA_INSTRUCTION = """把下面的对话压成 JSON，只输出 JSON，不要解释。字段：
{
  "goal": "当前目标，一句话",
  "constraints": ["用户明确要求或禁止的事，原文措辞"],
  "decisions": ["已经做出的决定"],
  "artifacts": ["涉及的文件路径或产出"],
  "open_items": ["还没做完的事"],
  "facts": ["仍然有效、后面还要用的事实，带数值/时间"]
}
要求：
- constraints 必须逐条保留用户原话里的限制，不得改写、不得合并；
- 不要编造对话里没出现过的内容；
- 没有内容的字段给空数组。"""


def extract_state_llm(
    messages: list,
    call,
    *,
    request: str = "",
    retries: int = 1,
) -> CompressionState:
    """让模型按 schema 抽一次，失败自动退回规则抽取。

    ``call`` 签名与 ``core.llm.chat`` 一致：接收 messages，返回 message dict。
    """
    fallback = extract_state(messages, request=request)
    payload = json.dumps(messages, ensure_ascii=False, default=str)[-40000:]
    for _ in range(max(0, retries) + 1):
        try:
            msg = call(
                [
                    {"role": "system", "content": _SCHEMA_INSTRUCTION},
                    {"role": "user", "content": payload},
                ],
                max_tokens=1200,
            )
            raw = str((msg or {}).get("content") or "").strip()
            if not raw:
                continue
            start, end = raw.find("{"), raw.rfind("}")
            if start < 0 or end <= start:
                continue
            state = CompressionState.from_dict(json.loads(raw[start : end + 1]))
            if not state.goal:
                state.goal = fallback.goal
            # 规则抓到的约束永远并进结果：模型漏掉的也不能丢
            state.constraints = _dedupe([*state.constraints, *fallback.constraints])
            return state
        except Exception:
            continue
    return fallback
