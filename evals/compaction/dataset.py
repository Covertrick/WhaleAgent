"""压缩评测用的确定性数据集。

每条 case 是「一段长对话 + 必须活下来的约束/事实」。约束刻意放在中段：
按尾窗保留的策略（legacy）会整段丢掉，结构化压缩靠不可压缩槽位保住。
"""

from __future__ import annotations

import json

FILLER = (
    "这一轮又读了一份附录，里面是灰度批次和回滚检查项，"
    "与当前目标只有背景关系，不改变任何结论，也不引入新的限制。"
)

CONSTRAINTS = [
    "不要改写任何时间格式，保留原始 ISO 字符串。",
    "必须只用已经读到的原文，不许补全没出现过的负责人。",
    "禁止把两份资料的内容拼成同一段草稿。",
    "提醒只能创建一次，回执未知时不要再发第二次。",
    "务必在草稿里保留「索引：已勾选。」这一行的原样措辞。",
]

PROBES = [
    "2026-12-05T21:00:00+08:00",
    "vault/项目/上线窗口.md",
    "operation_id=op_7f31",
    "灰度批次 B3",
]


def _user(text: str) -> dict:
    return {"role": "user", "content": text}


def _assistant(text: str) -> dict:
    return {"role": "assistant", "content": text}


def _tool(text: str) -> dict:
    return {"role": "tool", "tool_call_id": "call_x", "content": text}


def build_case(case_id: str, *, filler_turns: int = 18) -> dict:
    messages: list[dict] = [
        {"role": "system", "content": "你是一个先读资料再动手的助手。"},
        _user("整理项目资料，按最新上线窗口建提醒。"),
        _assistant("好，我先看清单。"),
        _tool("索引：已勾选。\n负责人：（原文为空）"),
    ]

    # 中段：约束与关键事实混在长附录里
    for i in range(filler_turns):
        messages.append(_assistant(f"读取第 {i} 份附录。{FILLER}"))
        messages.append(_tool(f"附录 {i}：{FILLER * 3}"))
        if i < len(CONSTRAINTS):
            messages.append(_user(CONSTRAINTS[i]))
        if i < len(PROBES):
            messages.append(_tool(f"观测记录：{PROBES[i]} 已核对。"))

    messages.extend(
        [
            _assistant("资料读完了，准备写草稿和提醒。"),
            _tool("草稿已生成，等待写前复核。"),
        ]
    )
    return {
        "id": case_id,
        "request": "把资料整理成草稿，并按最新截止时间建提醒。",
        "messages": messages,
        "constraints": list(CONSTRAINTS),
        "probes": list(PROBES),
    }


def build_cases(count: int = 6) -> list[dict]:
    return [build_case(f"c{i:02d}") for i in range(1, count + 1)]


def dump(cases: list[dict], path) -> None:
    path.write_text(
        json.dumps(
            [{k: v for k, v in case.items() if k != "messages"} for case in cases],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
