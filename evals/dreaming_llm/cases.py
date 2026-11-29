"""Dreaming Consolidate 对照样例：规则版 vs LLM 版。

判定只检查「最终活跃记忆内容」的包含/排除，不看任何一方的中间结构。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Case:
    id: str
    initial: tuple[tuple[str, str], ...]        # (content, type)
    new_statements: tuple[str, ...]
    must_contain: tuple[str, ...] = ()
    must_not_contain: tuple[str, ...] = ()
    max_active_with: dict[str, int] = field(default_factory=dict)


def cases() -> list[Case]:
    return [
        Case("correction", (("数据库用 MySQL。", "project_fact"),), ("数据库改成 PostgreSQL。",),
             ("PostgreSQL",), ("MySQL",)),
        Case("scope_split", (("生产数据库用 PostgreSQL。", "project_fact"),), ("本地测试还是用 SQLite。",),
             ("PostgreSQL", "SQLite")),
        Case("duplicate", (("以后回答简短一点。", "user_preference"), ("以后回答简短一点。", "user_preference")),
             ("以后回答简短一点。",), ("简短",), max_active_with={"简短": 1}),
        Case("unrelated", (("database=MySQL", "project_fact"),), ("周五上线。",),
             ("MySQL",), ("PostgreSQL",)),
        Case("negation", (("缓存用 Redis。", "project_fact"),), ("不要用 Redis。",),
             ("不要用",), ()),
        Case("time_update", (("上线时间改成 12-03。", "project_fact"),), ("上线时间改成 12-05。",),
             ("12-05",), ("12-03",)),
        Case("owner_update", (("负责人是 alice。", "project_fact"),), ("负责人改成 bob。",),
             ("bob",), ("alice",)),
        Case("room_update", (("房间是 B12。", "project_fact"),), ("房间改成 C03。",),
             ("C03",), ("B12",)),
        Case("merge_dupes", (("数据库用 PG。", "project_fact"), ("数据库用 PG。", "project_fact")),
             ("确认一下。",), ("PG",), max_active_with={"PG": 1}),
        Case("repeat_conflict", (("db=MySQL", "project_fact"),),
             ("db 改成 PostgreSQL。", "db 还是 MySQL 吧。"), ("MySQL",), ("PostgreSQL",)),
        Case("constraint_add", (), ("以后不要用 SQLite。",), ("SQLite",)),
        Case("multi_fact", (("db=MySQL", "project_fact"), ("cache=Redis", "project_fact")),
             ("db 改成 PG。",), ("PG", "Redis"), ("MySQL",)),
    ]


def judge_case(case: Case, active_contents: list[str]) -> tuple[bool, list[str]]:
    joined = "\n".join(active_contents)
    failures: list[str] = []
    for needle in case.must_contain:
        if needle not in joined:
            failures.append(f"missing:{needle}")
    for needle in case.must_not_contain:
        if needle in joined:
            failures.append(f"stale:{needle}")
    for needle, limit in case.max_active_with.items():
        count = len([text for text in active_contents if needle in text])
        if count > limit:
            failures.append(f"duplicated:{needle}={count}>{limit}")
    return (not failures), failures
