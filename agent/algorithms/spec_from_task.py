"""从任务文本与当前事实推导最小 TaskSpec。

规则版，只做「文本里提到了哪些事实」：
- 至少两个事实才值得组合，否则返回 None；
- 不猜写到哪里：target 固定为 "reply"，调用方可覆盖。
"""

from __future__ import annotations

from typing import Iterable

from agent.algorithms.planner_v3 import TaskSpec
from agent.memory.state_engine import KEY_ALIASES


def spec_from_task(
    text: str, fact_keys: Iterable[str], *, target: str = "reply"
) -> TaskSpec | None:
    body = str(text or "")
    available = [str(key).split("@", 1)[0] for key in fact_keys]
    found: list[str] = []
    for alias, key in KEY_ALIASES.items():
        if alias in body and key in available and key not in found:
            found.append(key)
    for key in available:
        if key and key in body and key not in found:
            found.append(key)
    if len(found) < 2:
        return None
    return TaskSpec(
        reads=tuple(found),
        write_target=str(target or "reply"),
        value_facts=tuple(found),
    )
