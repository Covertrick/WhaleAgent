"""PII / 密钥脱敏：写入 L0/L1 之前统一遮蔽，原文不落库。

只做高置信度模式：
- API key / secret / token / password 的赋值形态
- Bearer token
- 邮箱、中国大陆手机号
"""

from __future__ import annotations

import re

SECRET_PATTERNS = [
    re.compile(r"(?i)\b(sk|pk|rk)-[A-Za-z0-9]{12,}\b"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd|pwd)\s*[=:]\s*\S+"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{8,}\b"),
]

PII_PATTERNS = [
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
]

SECRET_MASK = "[REDACTED:secret]"
PII_MASK = "[REDACTED:pii]"


def redact(text: str) -> str:
    body = str(text or "")
    for pattern in SECRET_PATTERNS:
        body = pattern.sub(SECRET_MASK, body)
    for pattern in PII_PATTERNS:
        body = pattern.sub(PII_MASK, body)
    return body


def has_sensitive(text: str) -> bool:
    body = str(text or "")
    return any(
        pattern.search(body) for pattern in SECRET_PATTERNS + PII_PATTERNS
    )
