"""生成一条**真实**的可观测性演示 Run：走真实 Orchestrator、真实账本、真实 trace。

不调用模型、不连 QQ：模型用脚本化替身，但状态提交、计划失效、证据事件、
Intent 账本全部走生产代码路径，因此控制台看到的是真数据。

    python scripts/seed_observability_demo.py

四轮对话各开一个 Run（和真实 QQ 一致：一条消息一个 Run），
但共用一个 session → 同一个 task，状态跨轮累积。
输出最后一条 Run 的 id，用它看「状态 / 证据 / 计划 / 账本」。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.harness.effect import IntentStatus, RunStatus  # noqa: E402
from agent.harness.runtime import get_runtime  # noqa: E402
from agent.knowledge.evidence import record_read, reset as reset_evidence  # noqa: E402
from agent.observability import trace_store  # noqa: E402
from agent.orchestrator import Features, Orchestrator, get_store, reset_store  # noqa: E402
from agent.state import query  # noqa: E402
from agent.tools.routing import ToolSpec  # noqa: E402

DEMO_SPECS = {
    "read_note": ToolSpec("read_note", effects=("did:read_note",), cost=1.0, risk="low"),
    "write_draft": ToolSpec(
        "write_draft",
        effects=("did:write_draft",),
        requires=("did:read_note",),
        cost=2.0,
        risk="medium",
    ),
    "schedule_reminder": ToolSpec(
        "schedule_reminder",
        effects=("did:schedule_reminder",),
        requires=("did:read_note",),
        cost=3.0,
        risk="high",
        irreversible=True,
    ),
}

TURNS = [
    ("项目数据库先用 SQLite。", "read_note"),
    ("生产环境改成 PostgreSQL。", None),
    ("但是本地测试还是需要 SQLite。", None),
    ("按最新方案写草稿。", "write_draft"),
]


def _step(tool: str | None):
    calls = {"n": 0}

    def step(messages, tools=None, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1 and tool:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"c{calls['n']}",
                        "type": "function",
                        "function": {
                            "name": tool,
                            "arguments": json.dumps({"text": "demo"}),
                        },
                    }
                ],
            }
        return {"role": "assistant", "content": "已完成这一轮。"}

    return step


def _handlers() -> dict:
    return {
        "read_note": lambda **_: "已读：上线窗口.md",
        "write_draft": lambda **_: "草稿已写",
        "schedule_reminder": lambda **_: "UNKNOWN: 超时",
    }


def main() -> int:
    runtime = get_runtime()
    reset_store()
    reset_evidence()
    store = get_store()
    demo_task = "task:demo:demo:private"
    store.reset_task(demo_task)
    orchestrator = Orchestrator(store=store)
    tools = [
        {"type": "function", "function": {"name": name, "parameters": {}}}
        for name in DEMO_SPECS
    ]
    handlers = _handlers()
    history: list[dict] = []
    runs: list[str] = []

    for index, (text, tool) in enumerate(TURNS):
        run = runtime.start_run(
            channel="demo", user_id="demo", group_id=None, text=text
        )
        runs.append(run.run_id)
        last = index == len(TURNS) - 1
        with runtime.activate(run):
            runtime.bind_policy(run, "react", "1")
            with patch("agent.policies.react.model_step", _step(tool)):
                outcome = orchestrator.run_turn(
                    task_id=f"task:{run.session_key}",
                    text=text,
                    history=history,
                    tools=tools,
                    handlers=handlers,
                    max_rounds=3,
                    channel="demo",
                    features=Features(),
                    specs_override=DEMO_SPECS,
                    run=run,
                )
            history.append({"role": "user", "content": text})
            history.append({"role": "assistant", "content": outcome.reply})

            if last:
                # 证据：先读旧修订、再读新修订 → stale + refreshed（追加到本 Run 的 trace）
                trace_store.start_trace(trace_id=run.run_id, channel="demo", text="evidence")
                try:
                    record_read(
                        [
                            SimpleNamespace(
                                path="Vault/项目/上线窗口.md",
                                source_hash="a" * 64,
                                revision="1764000000.0",
                            )
                        ],
                        query="上线窗口",
                    )
                    record_read(
                        [
                            SimpleNamespace(
                                path="Vault/项目/上线窗口.md",
                                source_hash="b" * 64,
                                revision="1764086400.0",
                            )
                        ],
                        query="上线窗口",
                    )
                finally:
                    trace_store.detach()

                # 不可逆操作进入 STARTED 后超时 → UNKNOWN，不自动重放
                intent = runtime.begin_intent(
                    run,
                    "schedule_reminder",
                    {"title": "上线提醒", "at": "2026-12-05T21:00:00+08:00"},
                )
                if not isinstance(intent, str):
                    runtime.complete_intent(
                        run,
                        intent,
                        status=IntentStatus.UNKNOWN,
                        error="timeout",
                        usage={"timed_out": True},
                    )

        runtime.finish(
            run,
            status=RunStatus.SUCCEEDED,
            reply=outcome.reply if last else "已完成这一轮。",
        )

    final = runs[-1]
    task_id = "task:demo:demo:private"
    state = store.load(task_id) if store.exists(task_id) else None
    bundle = query.run_bundle(final, state_store=store) or {}
    evidence = query.run_evidence(final) or {}
    plan_runs = []
    for run_id in runs:
        plans = query.run_plans(run_id) or {}
        if plans.get("timeline") or plans.get("nodes"):
            plan_runs.append((run_id, len(plans.get("timeline") or []), len(plans.get("nodes") or [])))

    print(f"runs     : {', '.join(runs)}")
    print(f"final run: {final}   ← 状态 / 证据 / 账本 用这个")
    print(f"task_id  : {task_id}")
    print(f"state    : v{state.version if state else '-'}  facts={len(state.active_facts()) if state else 0}")
    print(f"intents  : {len(bundle.get('intents') or [])}")
    print(f"evidence : {len(evidence.get('items') or [])} 条读取")
    if plan_runs:
        for run_id, timeline, nodes in plan_runs:
            print(f"plans    : {run_id}  timeline={timeline} nodes={nodes}   ← 计划页用这个")
    else:
        print("plans    : 本次没有计划事件")
    print("\n打开 http://127.0.0.1:8787/dash 的「状态 / 证据 / 计划 / 账本」页查看。")
    if "--debug" in sys.argv:
        for run_id in runs:
            data = trace_store.read_trace(run_id) or {"records": []}
            print(run_id, [r["type"] for r in data["records"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
