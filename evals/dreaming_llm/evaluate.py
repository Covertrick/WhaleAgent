"""Dreaming Consolidate 对照：规则版 vs LLM 版（真实模型）。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from evals.dreaming_llm.cases import Case, cases, judge_case


def _build_db(case: Case, root: Path) -> tuple[Path, str, list[str]]:
    from agent.memory.dreaming.notes import NoteStore
    from agent.memory.dreaming.transcripts import TranscriptStore

    db = root / f"{case.id}.db"
    tr = TranscriptStore(db)
    notes = NoteStore(db)
    owner = "u1"
    from agent.memory.state_engine import extract_claims

    def _normalize(text: str) -> tuple[str, str]:
        claims = [c for c in extract_claims(text, 0, last_key="") if c.kind == "fact"]
        if not claims:
            return text, "default"
        claim = claims[-1]
        return f"{claim.key}={claim.value}", claim.scope or "default"

    source_ids = []
    for index, (content, type_) in enumerate(case.initial):
        normalized, scope = _normalize(content)
        event = tr.append(
            owner_id=owner,
            event_type="user_message",
            content=content,
            source_kind="seed",
            source_ref=f"{case.id}-seed-{index}",
            role="user",
            ts=f"2026-03-0{index + 1}T00:00:00+00:00",
        )
        note_id = notes.add(
            owner_id=owner,
            content=normalized,
            type=type_,
            scope=scope,
            source_event_ids=[event],
        )
        notes.promote(note_id)
        source_ids.append(event)
    last_seed_ts = f"2026-03-0{max(1, len(case.initial))}T00:00:00+00:00"
    tr.set_meta(f"cursor:{owner}", last_seed_ts)
    for index, text in enumerate(case.new_statements):
        tr.append(
            owner_id=owner,
            event_type="user_message",
            content=text,
            source_kind="new",
            source_ref=f"{case.id}-new-{index}",
            role="user",
            ts=f"2026-04-0{index + 1}T00:00:00+00:00",
        )
    return db, owner, source_ids


def _active(db: Path, owner: str) -> list[str]:
    from agent.memory.dreaming.notes import NoteStore

    return [
        n["content"]
        for n in NoteStore(db).list_notes(owner_id=owner, status="VERIFIED", limit=200)
    ]


def run_rules(case: Case) -> tuple[bool, list[str]]:
    from agent.memory.dreaming.pipeline import DreamingPipeline

    with tempfile.TemporaryDirectory() as tmp:
        db, owner, _ = _build_db(case, Path(tmp))
        DreamingPipeline(db).run(owner_id=owner, max_events=50)
        return judge_case(case, _active(db, owner))


def run_llm(case: Case, *, model_step=None) -> tuple[bool, list[str], int, int]:
    from agent.memory.dreaming.consolidate_llm import consolidate

    usage = {"tokens": 0}
    if model_step is None:
        from agent.core import llm
        from agent.core.model_step import model_step as base

        llm.set_usage_hook(
            lambda u: usage.__setitem__("tokens", usage["tokens"] + int(u.get("total_tokens") or 0))
        )

        def model_step(messages, tools=None, **kwargs):
            return base(messages, tools, **kwargs)

    with tempfile.TemporaryDirectory() as tmp:
        db, owner, _ = _build_db(case, Path(tmp))
        result = consolidate(db, owner, model_step=model_step)
        ok, failures = judge_case(case, _active(db, owner))
        try:
            from agent.core import llm

            llm.set_usage_hook(None)
        except Exception:
            pass
        return ok, failures, len(result.get("applied") or []), usage["tokens"]


def main() -> int:
    import agent.config as config

    config.MODEL_NAME = "deepseek-flash"
    rows = []
    for case in cases():
        rules_ok, rules_fail = run_rules(case)
        llm_ok, llm_fail, ops, tokens = run_llm(case)
        rows.append(
            {
                "case": case.id,
                "rules_ok": rules_ok,
                "rules_fail": rules_fail,
                "llm_ok": llm_ok,
                "llm_fail": llm_fail,
                "llm_ops": ops,
                "llm_tokens": tokens,
            }
        )
        print(
            f"{case.id:<16} rules={'Y' if rules_ok else 'N'} llm={'Y' if llm_ok else 'N'} "
            f"{rules_fail or llm_fail}"
        )
    rules_pass = len([r for r in rows if r["rules_ok"]])
    llm_pass = len([r for r in rows if r["llm_ok"]])
    summary = {
        "model": "deepseek-flash",
        "cases": len(rows),
        "rules_passed": rules_pass,
        "llm_passed": llm_pass,
        "llm_tokens_total": sum(r["llm_tokens"] for r in rows),
        "rows": rows,
    }
    out = Path(__file__).resolve().parents[2] / "evals" / "dreaming_llm" / "results.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nrules {rules_pass}/{len(rows)}  llm {llm_pass}/{len(rows)} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
