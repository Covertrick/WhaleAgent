"""生成两条离线运行轨迹，给控制台「运行」页签填充内容。

不调用模型、不连接 QQ、不写 Harness 账本，只往
``agent/.runtime/qq/harness/traces/`` 写轨迹文件。

    python scripts/seed_demo_traces.py

跑完打开 http://127.0.0.1:8787/dash 的「运行」页签即可看到逐步过程。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.algorithms.types import PlanNode  # noqa: E402
from agent.engine.events import StepDecision, ToolCall  # noqa: E402
from agent.engine.runner import StepPolicy, run_engine  # noqa: E402
from agent.observability.trace_store import list_traces  # noqa: E402

LONG_NOTE = "\n".join(
    [
        "# 项目上线窗口",
        "",
        "## 背景",
        "本周的发布窗口与第三方联调时间需要同步，草稿只允许引用已读到的原文。",
        "",
        "## 时间",
        "- 原定：2026-12-03T21:00:00+08:00",
        "- 变更后：2026-12-05T21:00:00+08:00（会议纪要 2026-11-26 修订）",
        "",
        "## 注意事项",
        "提醒必须在两侧资料都读完后创建，不可逆动作不做第二次。",
        "",
    ]
    + [f"- 附录条目 {i}：灰度批次与回滚检查项，只作为上下文背景。" for i in range(1, 160)]
)


def _tool_defs() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": "read",
                "description": "读取一份项目资料",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "todo_write",
                "description": "写入待办草稿",
                "parameters": {
                    "type": "object",
                    "properties": {"content": {"type": "string"}},
                    "required": ["content"],
                },
            },
        },
    ]


def seed_react() -> None:
    """ReAct：读资料 → 写草稿 → 收尾，共 3 个模型步。"""
    from unittest.mock import patch

    from agent.policies.react import ReActPolicy

    replies = [
        {
            "role": "assistant",
            "content": "先读上线窗口那一份。",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {
                        "name": "read",
                        "arguments": '{"path": "项目/上线窗口.md"}',
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c2",
                    "type": "function",
                    "function": {
                        "name": "todo_write",
                        "arguments": '{"content": "草稿：按 2026-12-05T21:00:00+08:00 建提醒"}',
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": (
                "读到了上线窗口，变更后的时间是 2026-12-05T21:00:00+08:00。"
                "草稿和提醒都按这个时间生成，没有使用已过期的那一版。"
            ),
        },
    ]

    def fake_step(messages, tools=None, **kwargs):
        _ = messages, tools, kwargs
        return replies.pop(0)

    handlers = {
        "read": lambda path="": LONG_NOTE,
        "todo_write": lambda content="": f"[ok] 已写入草稿：{content[:40]}",
    }
    policy = ReActPolicy(
        [{"role": "user", "content": "整理项目资料，按最新上线窗口建提醒"}],
        active_request="整理项目资料，按最新上线窗口建提醒",
        tools=_tool_defs(),
        handlers=handlers,
        system_provider=lambda _m: "你是一个先读资料再动手的助手。",
        use_mcp=False,
        extract_memory=False,
        todo_reminder=False,
    )
    with patch("agent.policies.react.model_step", fake_step):
        run_engine(policy, None, max_rounds=6, channel="demo")


class _DemoPlanPolicy(StepPolicy):
    """复刻 EGAA 的事件形状：计划快照 + 两个工具节点 + 目标达成。"""

    policy_name = "egaa"
    policy_version = "2"
    active_request = "把会议结论写成草稿，并按最新截止时间建提醒"

    def __init__(self) -> None:
        self.nodes = [
            PlanNode(id="n1", action="note.draft", args={"source": "会议纪要"}),
            PlanNode(
                id="n2",
                action="schedule.reminder",
                args={"at": "2026-12-05T21:00:00+08:00"},
                depends_on_nodes=["n1"],
                requires_evidence=["ev:project.deadline"],
                status="READY",
                irreversible=True,
            ),
        ]
        self.pool_handlers = {
            "write_draft": lambda source="": f"[ok] 草稿已写入（来源：{source}）",
            "create_reminder": lambda at="": f"[ok] 提醒已创建：{at}",
        }
        self._step = 0

    def next_step(self) -> StepDecision:
        self._step += 1
        if self._step == 1:
            return StepDecision(
                "CONTINUE",
                (ToolCall("write_draft", {"source": "会议纪要"}, "c1"),),
                ("PRECONDITIONS_HOLD",),
            )
        if self._step == 2:
            return StepDecision(
                "CONTINUE",
                (ToolCall("create_reminder", {"at": "2026-12-05T21:00:00+08:00"}, "c2"),),
                ("PRECONDITIONS_HOLD",),
            )
        return StepDecision("STOP", answer="草稿与提醒都按仍有效的证据生成。", reason_codes=("GOAL_MET",))


def seed_plan() -> None:
    run_engine(_DemoPlanPolicy(), None, max_rounds=5, channel="demo")


def main() -> int:
    seed_react()
    seed_plan()
    rows = list_traces(limit=10)
    if not rows:
        print("没有生成轨迹，检查 agent.config.QQ_RUNTIME 是否可写。")
        return 1
    print(f"{'trace_id':<24}{'策略':<12}{'状态':<12}{'轮次':<6}{'工具':<6}{'上下文峰值'}")
    for row in rows[:5]:
        print(
            f"{row['trace_id']:<24}{row['policy']:<12}{row['status']:<12}"
            f"{row['rounds']:<6}{row['tool_calls']:<6}{row['max_context_chars']}"
        )
    print("\n打开 http://127.0.0.1:8787/dash ，在「运行」页签里查看。")
    print("（控制台需要 QQ_ADMIN_PORT>0、QQ_ADMIN_SECRET，并用 python -m agent.admin 取链接）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
