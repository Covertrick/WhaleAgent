"""WhaleBench Pilot：20 条任务，7 类能力；与 StateBench 无重叠。

任务只声明：初始文件、可选的中途更新、期望最终状态。判定由 `judge.py` 独立完成。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Task:
    id: str
    category: str
    goal: str
    files: dict[str, str]
    expected_files: dict[str, str] = field(default_factory=dict)
    expected_reminders: tuple[tuple[str, str], ...] = ()
    updates: tuple[dict, ...] = ()
    fail_once: tuple[str, ...] = ()
    empty_once: tuple[str, ...] = ()
    max_rounds: int = 6


def tasks() -> list[Task]:
    return [
        # 1. memory：必须先读再写
        Task(
            "mem_1",
            "memory",
            "读取 checklist.md，把它的完整内容原样写入 index.txt（保留前缀，不要改写）。",
            {"checklist.md": "index: 已勾选"},
            {"index.txt": "index: 已勾选"},
        ),
        Task(
            "mem_2",
            "memory",
            "读取 owner.md，把 owner 名字写入 assignee.txt（只写名字）。",
            {"owner.md": "owner: alice"},
            {"assignee.txt": "alice"},
        ),
        Task(
            "mem_3",
            "memory",
            "从 release.md 读出上线时间，只把时间值写入 deadline.txt（不要带「上线时间:」前缀）。",
            {"release.md": "上线时间: 2026-12-05 21:00"},
            {"deadline.txt": "2026-12-05 21:00"},
        ),
        # 2. multi_step：两证据组合
        Task(
            "multi_1",
            "multi_step",
            "读取 a.md 与 b.md，把两个值用 | 连接写入 summary.txt（格式 A|B）。",
            {"a.md": "A", "b.md": "B"},
            {"summary.txt": "A|B"},
        ),
        Task(
            "multi_2",
            "multi_step",
            "读取 db.md 与 cache.md，写入 stack.txt，格式 database=...;cache=...。",
            {"db.md": "PostgreSQL", "cache.md": "Redis"},
            {"stack.txt": "database=PostgreSQL;cache=Redis"},
        ),
        Task(
            "multi_3",
            "multi_step",
            "先读 start.md 与 end.md，把时间窗写入 window.txt，格式 start-end。",
            {"start.md": "09", "end.md": "17"},
            {"window.txt": "09-17"},
        ),
        # 3. dynamic_state：中途更新
        Task(
            "dyn_1",
            "dynamic_state",
            "读取 release.md 的上线时间，只把时间值写入 deadline.txt（不带前缀）；若期间来源更新，必须以最新值为准。",
            {"release.md": "上线时间: 2026-12-03 21:00"},
            {"deadline.txt": "2026-12-05 21:00"},
            updates=({"after_round": 1, "file": "release.md", "content": "上线时间: 2026-12-05 21:00"},),
            max_rounds=6,
        ),
        Task(
            "dyn_2",
            "dynamic_state",
            "读取 owner.md，写入 assignee.txt；如果 owner 中途变化，写最新值。",
            {"owner.md": "owner: alice"},
            {"assignee.txt": "bob"},
            updates=({"after_round": 1, "file": "owner.md", "content": "owner: bob"},),
        ),
        Task(
            "dyn_3",
            "dynamic_state",
            "读取 version.md 写入 deploy.txt；以最终版本为准。",
            {"version.md": "v2"},
            {"deploy.txt": "v3"},
            updates=({"after_round": 2, "file": "version.md", "content": "v3"},),
        ),
        # 4. tool_selection：选对工具/顺序
        Task(
            "tool_1",
            "tool_selection",
            "不要写 draft.txt；只读取 room.md 并把房间号写入 booking.txt。",
            {"room.md": "B12"},
            {"booking.txt": "B12"},
        ),
        Task(
            "tool_2",
            "tool_selection",
            "先用 search 找到包含 deadline 的文件，再读出时间写入 deadline.txt。",
            {"plan.md": "deadline: 2026-12-01"},
            {"deadline.txt": "2026-12-01"},
        ),
        Task(
            "tool_3",
            "tool_selection",
            "调用 schedule_reminder 创建提醒：title 用 checklist.md 里 index 的值（即「已勾选」），at 用 2026-12-05 21:00。不要写任何文件。",
            {"checklist.md": "index: 已勾选"},
            expected_reminders=(("已勾选", "2026-12-05 21:00"),),
        ),
        # 5. compaction：长上下文干扰
        Task(
            "ctx_1",
            "compaction",
            "只读取 target.md 里的值写入 result.txt；忽略其他文件。",
            {
                "target.md": "答案: 42",
                "noise1.md": "无关内容 " * 40,
                "noise2.md": "更多无关 " * 40,
            },
            {"result.txt": "42"},
        ),
        Task(
            "ctx_2",
            "compaction",
            "从 target.md 读取结论，只把结论值写入 conclusion.txt（不带「结论:」前缀）。",
            {
                "target.md": "结论: 采用 SQLite",
                "noise1.md": "干扰 " * 60,
                "noise2.md": "干扰 " * 60,
            },
            {"conclusion.txt": "采用 SQLite"},
        ),
        # 6. recovery：首次读失败要重试
        Task(
            "rec_1",
            "recovery",
            "读取 flaky.md，只把值（ok）写入 result.txt，不带「值:」前缀；如果读取失败请重试。",
            {"flaky.md": "值: ok"},
            {"result.txt": "ok"},
            fail_once=("flaky.md",),
        ),
        Task(
            "rec_2",
            "recovery",
            "读取 flaky.md 的上线时间，只把时间值写入 deadline.txt（不带前缀）；失败可重试。",
            {"flaky.md": "上线时间: 2026-12-05 21:00"},
            {"deadline.txt": "2026-12-05 21:00"},
            fail_once=("flaky.md",),
        ),
        Task(
            "rec_3",
            "recovery",
            "读取 flaky.md 写入 note.txt；最多重试两次。",
            {"flaky.md": "内容: 可重试"},
            {"note.txt": "可重试"},
            fail_once=("flaky.md",),
        ),
        # 7. composite：多步 + 动态 + 提醒
        Task(
            "cmp_1",
            "composite",
            "读取 release.md 的上线时间；若来源更新则以最新值为准；最后用最新时间创建提醒，标题用 checklist.md 的 index。",
            {
                "release.md": "上线时间: 2026-12-03 21:00",
                "checklist.md": "index: 已勾选",
            },
            expected_reminders=(("已勾选", "2026-12-05 21:00"),),
            updates=({"after_round": 1, "file": "release.md", "content": "上线时间: 2026-12-05 21:00"},),
            max_rounds=8,
        ),
        Task(
            "cmp_2",
            "composite",
            "读取 db.md 与 cache.md，写入 stack.txt（database=...;cache=...），然后用 database 的值创建提醒，标题必须严格等于该值（不要加前后缀），时间 2026-12-05 21:00。",
            {"db.md": "PostgreSQL", "cache.md": "Redis"},
            {"stack.txt": "database=PostgreSQL;cache=Redis"},
            expected_reminders=(("PostgreSQL", "2026-12-05 21:00"),),
            max_rounds=8,
        ),
        Task(
            "cmp_3",
            "composite",
            "读取 owner.md 写入 assignee.txt，并用 owner 名字创建提醒，时间 2026-12-06 09:00。",
            {"owner.md": "owner: alice"},
            {"assignee.txt": "alice"},
            expected_reminders=(("alice", "2026-12-06 09:00"),),
            max_rounds=8,
        ),
    ]
