"""EGAA v3 独立任务集：12 条，与 StateBench 无重叠。

任务只声明：初始事实、目标槽位、期望最终值、何时发生什么变化。
判定完全由 `expected` 与 `stale_values` 决定，不依赖任何策略的规则。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Task:
    id: str
    kind: str
    facts: dict[str, str]
    target: str
    expected: str
    sources: tuple[str, ...]
    template: str = ""
    joiner: str = " / "
    # 执行到 write 之后才发生的变化：{fact: new_value}
    change_after_write: dict[str, str] = field(default_factory=dict)
    # 与目标无关的变化，用于验证「不该重规划」
    unrelated_change: dict[str, str] = field(default_factory=dict)
    stale_values: tuple[str, ...] = ()


def tasks() -> list[Task]:
    return [
        # 单证据：所有策略都应成功
        Task("s1", "single", {"deadline": "12-05"}, "reminder", "12-05", ("deadline",)),
        Task("s2", "single", {"owner": "alice"}, "assignee", "alice", ("owner",)),
        Task("s3", "single", {"room": "B12"}, "booking", "B12", ("room",)),
        Task("s4", "single", {"version": "v2"}, "deploy", "v2", ("version",)),
        # 多证据：v2 单 value_from 表达不了
        Task(
            "m1",
            "multi",
            {"start": "09", "end": "17"},
            "window",
            "09..17",
            ("start", "end"),
            template="{start}..{end}",
            stale_values=("09", "17"),
        ),
        Task(
            "m2",
            "multi",
            {"db": "PostgreSQL", "cache": "Redis"},
            "stack",
            "PostgreSQL+Redis",
            ("db", "cache"),
            template="{db}+{cache}",
            stale_values=("PostgreSQL", "Redis"),
        ),
        Task(
            "m3",
            "multi",
            {"city": "上海", "office": "张江"},
            "address",
            "上海/张江",
            ("city", "office"),
            joiner="/",
            stale_values=("上海", "张江"),
        ),
        Task(
            "m4",
            "multi",
            {"prod": "PostgreSQL", "test": "SQLite"},
            "matrix",
            "prod=PostgreSQL;test=SQLite",
            ("prod", "test"),
            template="prod={prod};test={test}",
            stale_values=("PostgreSQL", "SQLite"),
        ),
        # 写入后来源变化：需要局部修复（重写目标）
        Task(
            "c1",
            "post_write_change",
            {"release": "12-03"},
            "reminder",
            "12-05",
            ("release",),
            change_after_write={"release": "12-05"},
            stale_values=("12-03",),
        ),
        Task(
            "c2",
            "post_write_change",
            {"owner": "alice"},
            "assignee",
            "bob",
            ("owner",),
            change_after_write={"owner": "bob"},
            stale_values=("alice",),
        ),
        # 无关变化：不应该触发重规划
        Task(
            "i1",
            "irrelevant_change",
            {"room": "B12", "weather": "rain"},
            "booking",
            "B12",
            ("room",),
            unrelated_change={"weather": "sunny"},
        ),
        Task(
            "i2",
            "irrelevant_change",
            {"version": "v2", "note": "draft"},
            "deploy",
            "v2",
            ("version",),
            unrelated_change={"note": "final"},
        ),
    ]
