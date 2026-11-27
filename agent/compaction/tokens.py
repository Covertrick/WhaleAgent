"""token 估算：优先 tiktoken，没有就用校准过的启发式。

离线环境常常装不上 tiktoken，所以默认走启发式：
CJK 约 0.75 token/字，ASCII 约 4 字符/token，其余按 0.35。
provider 每次返回真实 ``prompt_tokens`` 时用 EWMA 校准比例，
把「估出来的字符数」逐步拉近真实值。
"""

from __future__ import annotations

import json
import re
import threading

_TIKTOKEN = None
_TIKTOKEN_TRIED = False

_LOCK = threading.Lock()
_RATIO = 1.0
_SAMPLES = 0
_ALPHA = 0.2

_CJK = re.compile(
    "[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\uac00-\ud7af\uff00-\uffef]"
)
_MESSAGE_OVERHEAD = 4


def _encoding():
    global _TIKTOKEN, _TIKTOKEN_TRIED
    if _TIKTOKEN_TRIED:
        return _TIKTOKEN
    _TIKTOKEN_TRIED = True
    try:
        import tiktoken

        _TIKTOKEN = tiktoken.get_encoding("cl100k_base")
    except Exception:
        _TIKTOKEN = None
    return _TIKTOKEN


def _raw_estimate(text: str) -> float:
    if not text:
        return 0.0
    cjk = len(_CJK.findall(text))
    rest = len(text) - cjk
    ascii_letters = len(re.findall(r"[A-Za-z0-9]", text))
    ascii_other = max(0, rest - ascii_letters)
    return cjk * 0.75 + ascii_letters * 0.25 + ascii_other * 0.35


def count_text(text: str) -> int:
    """一段文本的 token 数。"""
    if not text:
        return 0
    encoder = _encoding()
    if encoder is not None:
        try:
            return len(encoder.encode(text, disallowed_special=()))
        except Exception:
            pass
    return max(1, int(round(_raw_estimate(text) * _RATIO)))


def count_messages(messages: list) -> int:
    """OpenAI 风格 messages 的 token 数，含每条消息的固定开销。"""
    total = 0
    for message in messages or []:
        total += _MESSAGE_OVERHEAD
        total += count_text(str(message.get("content") or ""))
        calls = message.get("tool_calls")
        if calls:
            total += count_text(json.dumps(calls, ensure_ascii=False, default=str))
        tool_id = message.get("tool_call_id")
        if tool_id:
            total += 2
    return total + 2


def count_tools(tools: list | None) -> int:
    if not tools:
        return 0
    return count_text(json.dumps(tools, ensure_ascii=False, default=str))


def calibrate(estimated: int, actual: int) -> float:
    """用真实 usage 校准比例。返回校准后的 ratio。"""
    global _RATIO, _SAMPLES
    if estimated <= 0 or actual <= 0:
        return _RATIO
    observed = actual / estimated
    if observed < 0.2 or observed > 5.0:
        return _RATIO
    with _LOCK:
        _RATIO = (1 - _ALPHA) * _RATIO + _ALPHA * observed
        _SAMPLES += 1
        return _RATIO


def ratio() -> float:
    return _RATIO


def sample_count() -> int:
    return _SAMPLES


def reset() -> None:
    """测试用：清掉校准状态。"""
    global _RATIO, _SAMPLES
    with _LOCK:
        _RATIO = 1.0
        _SAMPLES = 0
