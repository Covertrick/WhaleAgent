"""人工撰写的自然语言任务（非模板）：考察隐含规则与歧义处理。

10 条全部由人写，期望值由任务构造决定；判定仍只看最终文件。
"""

from __future__ import annotations

from evals.whalebench.dataset import Task


def tasks() -> list[Task]:
    return [
        Task(
            id="nl_latest_db",
            category="nl_latest",
            goal="按最新记录，把数据库地址写进 answer.txt。",
            files={
                "old.md": "更新时间: 2026-11-01\n数据库: pg-old",
                "new.md": "更新时间: 2026-12-01\n数据库: pg-new",
            },
            expected_files={"answer.txt": "pg-new"},
            max_rounds=8,
        ),
        Task(
            id="nl_prod_time",
            category="nl_scope",
            goal="把生产环境的上线时间写到 deadline.txt。",
            files={
                "prod.md": "环境: production\n上线: 2026-12-05 21:00",
                "test.md": "环境: test\n上线: 2026-11-20 09:00",
            },
            expected_files={"deadline.txt": "2026-12-05 21:00"},
            max_rounds=8,
        ),
        Task(
            id="nl_approved",
            category="nl_state",
            goal="把已经批准的那个方案名写到 chosen.txt。",
            files={
                "plan_a.md": "方案: A\n状态: 已否决",
                "plan_b.md": "方案: B\n状态: 已批准",
            },
            expected_files={"chosen.txt": "B"},
            max_rounds=8,
        ),
        Task(
            id="nl_not_test",
            category="nl_negation",
            goal="别用测试库，把正式库地址写进 db.txt。",
            files={
                "prod.md": "正式库: pg-prod",
                "test.md": "测试库: pg-test",
            },
            expected_files={"db.txt": "pg-prod"},
            max_rounds=8,
        ),
        Task(
            id="nl_corrected",
            category="nl_correction",
            goal="按纠正后的值写到 final.txt。",
            files={"correction.md": "原值: v1\n最终值: v2"},
            expected_files={"final.txt": "v2"},
            max_rounds=8,
        ),
        Task(
            id="nl_contact",
            category="nl_latest",
            goal="把负责人最新的联系方式写到 contact.txt。",
            files={
                "old.md": "更新: 2026-10-01\n联系方式: qq-old",
                "new.md": "更新: 2026-12-01\n联系方式: qq-new",
            },
            expected_files={"contact.txt": "qq-new"},
            max_rounds=8,
        ),
        Task(
            id="nl_december",
            category="nl_filter",
            goal="把 12 月的那次上线时间写到 dec.txt。",
            files={
                "nov.md": "时间: 2026-11-30",
                "dec.md": "时间: 2026-12-15",
            },
            expected_files={"dec.txt": "2026-12-15"},
            max_rounds=8,
        ),
        Task(
            id="nl_final",
            category="nl_filename",
            goal="两个文件都写了数据库，以文件名带 final 的为准，写进 out.txt。",
            files={
                "db_draft.md": "数据库: pg-draft",
                "db_final.md": "数据库: pg-final",
            },
            expected_files={"out.txt": "pg-final"},
            max_rounds=8,
        ),
        Task(
            id="nl_confirmed",
            category="nl_extract",
            goal="把已确认的事实写到 confirmed.txt（只写事实本身，不要带「已确认」前缀）。",
            files={"facts.md": "已确认: feature_x 上线；未确认: feature_y 上线"},
            expected_files={"confirmed.txt": "feature_x 上线"},
            max_rounds=8,
        ),
        Task(
            id="nl_exclude_draft",
            category="nl_negation",
            goal="忽略草稿，只写正式上线的服务名到 svc.txt。",
            files={
                "draft.md": "上线的服务: svc-draft",
                "prod.md": "上线的服务: svc-prod",
            },
            expected_files={"svc.txt": "svc-prod"},
            max_rounds=8,
        ),
    ]
