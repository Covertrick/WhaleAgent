"""Dreaming 五个验收实验：纠错、合并、隔离、注入降级、发布失败不损坏旧版本。

    python scripts/dreaming_acceptance.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.memory.dreaming.notes import NoteStore  # noqa: E402
from agent.memory.dreaming.pipeline import DreamingPipeline  # noqa: E402
from agent.memory.dreaming.transcripts import TranscriptStore  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))


def seed(tr: TranscriptStore, owner: str, texts: list[str], day: str = "01") -> None:
    for index, text in enumerate(texts):
        tr.append(
            owner_id=owner,
            event_type="user_message",
            content=text,
            source_kind="test",
            source_ref=f"{owner}-{day}#{index}",
            role="user",
            ts=f"2026-{day}-{index + 1:02d}T00:00:00+00:00",
        )


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "dreaming.db"
        tr = TranscriptStore(db)
        notes = NoteStore(db)

        # E1 纠错
        seed(tr, "u1", ["生产数据库用 MySQL。", "生产数据库改成 PostgreSQL。"])
        pipe = DreamingPipeline(db)
        out = pipe.run(owner_id="u1")
        rows = notes.list_notes(owner_id="u1")
        mysql = next((n for n in rows if n["content"] == "database=MySQL"), None)
        pg = next((n for n in rows if n["content"] == "database=PostgreSQL"), None)
        check(
            "E1 纠错：旧值 SUPERSEDED、新值 VERIFIED",
            bool(mysql and pg and mysql["status"] == "SUPERSEDED" and pg["status"] == "VERIFIED"),
            f"mysql={mysql and mysql['status']} pg={pg and pg['status']}",
        )
        check(
            "E1 纠错：版本已发布",
            out["status"] == "published"
            and out["manifest"]["output_version"] == "memory_v1",
            f"version={out['manifest'].get('output_version')}",
        )

        # E2 合并重复
        seed(tr, "u2", ["以后回答简短一点。"] * 3, day="02")
        pipe.run(owner_id="u2")
        rows2 = notes.list_notes(owner_id="u2")
        pref = [n for n in rows2 if n["type"] == "user_preference"]
        check(
            "E2 合并：3 条重复只留 1 条笔记、来源 3 个",
            len(pref) == 1 and len(pref[0]["source_ids"]) == 3,
            f"notes={len(pref)} sources={[len(p['source_ids']) for p in pref]}",
        )

        # E3 隔离
        seed(tr, "u3", ["数据库用 MySQL。"], day="03")
        seed(tr, "u4", ["数据库用 PostgreSQL。"], day="04")
        pipe.run(owner_id="u3")
        pipe.run(owner_id="u4")
        u3 = [n["content"] for n in notes.list_notes(owner_id="u3")]
        u4 = [n["content"] for n in notes.list_notes(owner_id="u4")]
        check(
            "E3 隔离：两个用户互不污染",
            "database=MySQL" in u3 and "database=PostgreSQL" in u4
            and "database=PostgreSQL" not in u3 and "database=MySQL" not in u4,
            f"u3={u3} u4={u4}",
        )

        # E4 注入降级
        injected = pipe.build_injected(owner_id="u1", budget_tokens=8)
        all_u1 = [n["content"] for n in notes.list_notes(owner_id="u1")]
        check(
            "E4 注入：超预算被裁掉，但下层仍可检索",
            injected["token_count"] <= 8 and len(all_u1) >= 1,
            f"tokens={injected['token_count']} notes={all_u1}",
        )

        # E5 发布失败不影响旧版本
        before = pipe.current_version("u1")
        seed(tr, "u1", ["生产数据库改成 SQLite。"], day="05")

        def boom(_manifest):
            raise RuntimeError("validation failed")

        failed = False
        try:
            pipe.run(owner_id="u1", validate_hook=boom)
        except RuntimeError:
            failed = True
        check(
            "E5 发布失败：指针仍指向旧版本",
            failed and pipe.current_version("u1") == before,
            f"before={before} after={pipe.current_version('u1')}",
        )

        # 回滚
        pipe.rollback(owner_id="u1", version="memory_v1")
        rows_after = notes.list_notes(owner_id="u1")
        pg_after = next((n for n in rows_after if n["content"] == "database=PostgreSQL"), None)
        check(
            "E5 回滚：v1 快照可恢复",
            pg_after is not None and pg_after["status"] == "VERIFIED",
            f"pg={pg_after and pg_after['status']}",
        )

    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")
    failed_count = len([r for r in results if not r[1]])
    print(f"\n{len(results) - failed_count}/{len(results)} 通过")
    return 1 if failed_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
