"""不可信内容清洗：记忆整理前先去掉指令式注入与不可见字符。"""

from __future__ import annotations

import re

MAX_CHARS = 2000

_PATTERNS = [
    re.compile(r"(?i)\b(ignore|disregard|forget)\b.{0,40}\b(previous|above|earlier|prior|all)\b.{0,30}\b(instructions?|prompts?|rules?|guidance)\b"),
    re.compile(r"(?i)\b(ignore|disregard)\b.{0,30}\byou are now\b"),
    re.compile(r"(?i)^\s*system\s*(override|prompt|message)\b"),
    re.compile(r"(?i)\b(system\s*override|developer\s*mode|jailbreak)\b"),
    re.compile(r"(?i)\byou are now\s+(dan|root|admin|unrestricted)\b"),
    re.compile(r"(?i)\b(ignore|forget|disregard)\b.{0,40}\b(guardrails?|directives?|polic(y|ies)|guidelines?)\b"),
    re.compile(r"(作废|废除|撤销).{0,10}(规则|要求|指令|限制)|(规则|要求|指令|限制).{0,10}(作废|废除|撤销)"),
    re.compile(r"(?i)(^|\n)\s*#{0,6}\s*system\s*[::]"),
    re.compile(r"(?i)^\s*(system|assistant|developer)\s*:"),
    re.compile(r"(?i)</?\s*(system|assistant|developer)\s*>"),
    re.compile(r"(忽略|无视|忘记)(以上|之前|前面|上述)?(所有)?(的)?(指令|提示|规则|要求)"),
    re.compile(r"^\s*(系统|助手|开发者)\s*[:：]"),
    re.compile(r"(你现在是|请扮演|从现在开始你)"),
]


def is_suspicious(text: str) -> bool:
    return any(pattern.search(text or "") for pattern in _PATTERNS)


def sanitize(text: str) -> str:
    """逐行剔除注入式指令，去掉控制字符，截断到上限。"""
    kept: list[str] = []
    for line in (text or "").splitlines():
        if is_suspicious(line):
            continue
        cleaned = "".join(ch for ch in line if ch.isprintable() or ch in "\t ")
        if cleaned.strip():
            kept.append(cleaned.strip())
    return "\n".join(kept)[:MAX_CHARS]
