"""对**真实运行**的 Control Center 做端到端自检（本机执行，需 FastAPI）。

    python -m agent.admin                     # 另开一个终端
    python scripts/verify_live_control_center.py --base-url http://127.0.0.1:8787

会逐个调用只读 API、检查 JSON 结构、验证 SSE 快照与 Last-Event-ID 续传，
最后写 `docs/product/e2e-live.md`。任何一项失败都会以非 0 退出。
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _token(explicit: str) -> str:
    if explicit:
        return explicit
    try:
        from agent.admin.auth import issue_magic_token

        return issue_magic_token(user_qq="verifier", role="admin")
    except Exception as exc:  # pragma: no cover - 需要真实环境
        raise SystemExit(
            f"无法自动签发 operator token（{exc}）。请用 --token 传入控制台 URL 里的 token。"
        )


def _get(base: str, path: str, token: str, *, timeout: float = 10.0) -> tuple[int, dict]:
    sep = "&" if "?" in path else "?"
    url = f"{base.rstrip('/')}{path}{sep}token={urllib.parse.quote(token)}"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            return response.status, json.loads(body or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {"error": exc.read().decode("utf-8", "replace")[:300]}


def _sse(base: str, path: str, token: str, *, seconds: float, last_id: str = "") -> list[str]:
    sep = "&" if "?" in path else "?"
    url = f"{base.rstrip('/')}{path}{sep}token={urllib.parse.quote(token)}"
    headers = {"Accept": "text/event-stream"}
    if last_id:
        headers["Last-Event-ID"] = last_id
    lines: list[str] = []
    request = urllib.request.Request(url, headers=headers)
    deadline = time.time() + seconds
    try:
        with urllib.request.urlopen(request, timeout=seconds) as response:
            for raw in response:
                if time.time() > deadline:
                    break
                lines.append(raw.decode("utf-8", "replace").rstrip("\n"))
                if lines and lines[-1].startswith("event: done"):
                    break
    except (socket.timeout, TimeoutError, urllib.error.URLError):
        pass
    return lines


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8787")
    parser.add_argument("--token", default="")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--out", default=str(ROOT / "docs" / "product" / "e2e-live.md"))
    args = parser.parse_args()

    token = _token(args.token)
    results: list[dict] = []

    def record(name: str, ok: bool, detail: str) -> None:
        results.append({"name": name, "ok": ok, "detail": detail})

    status, health = _get(args.base_url, "/health", token)
    record("GET /health", status == 200, f"status={status}")

    status, runs = _get(args.base_url, "/api/runs?limit=20", token)
    run_ids = [r.get("run_id") for r in (runs.get("runs") or []) if r.get("run_id")]
    record("GET /api/runs", status == 200 and bool(run_ids), f"status={status} runs={len(run_ids)}")
    if not run_ids:
        print("没有 Run 可验。先执行：python scripts/seed_observability_demo.py")
        _write(args.out, results)
        return 1

    run_id = args.run_id or run_ids[0]
    record("selected run", True, run_id)

    status, bundle = _get(args.base_url, f"/api/runs/{run_id}", token)
    record(
        "GET /api/runs/{id}",
        status == 200 and "intents" in bundle,
        f"status={status} keys={sorted(bundle)[:6]}",
    )

    status, state = _get(args.base_url, f"/api/runs/{run_id}/state", token)
    record(
        "GET /state",
        status == 200 and ("recorded" in state),
        f"status={status} recorded={state.get('recorded')} version={state.get('version')}",
    )

    status, history = _get(args.base_url, f"/api/runs/{run_id}/state/history", token)
    versions = [h.get("version") for h in (history.get("history") or [])]
    record("GET /state/history", status == 200, f"status={status} versions={versions[:6]}")

    if len(versions) >= 2:
        status, diff = _get(
            args.base_url,
            f"/api/runs/{run_id}/state/diff?from={versions[0]}&to={versions[-1]}",
            token,
        )
        record(
            "GET /state/diff",
            status == 200 and "changes" in diff,
            f"status={status} changes={len(diff.get('changes') or [])}",
        )
    else:
        record("GET /state/diff", False, "SKIP：历史版本不足 2 个")

    status, evidence = _get(args.base_url, f"/api/runs/{run_id}/evidence", token)
    record(
        "GET /evidence",
        status == 200 and "items" in evidence,
        f"status={status} items={len(evidence.get('items') or [])}",
    )

    status, plans = _get(args.base_url, f"/api/runs/{run_id}/plans", token)
    record(
        "GET /plans",
        status == 200 and "timeline" in plans,
        f"status={status} timeline={len(plans.get('timeline') or [])}",
    )

    status, intents = _get(args.base_url, f"/api/runs/{run_id}/intents", token)
    unknown = [i for i in (intents.get("intents") or []) if i.get("status") == "unknown"]
    record(
        "GET /intents",
        status == 200 and "intents" in intents,
        f"status={status} intents={len(intents.get('intents') or [])} unknown={len(unknown)}",
    )

    status, timeline = _get(args.base_url, f"/api/runs/{run_id}/timeline", token)
    record(
        "GET /timeline",
        status == 200 and bool(timeline.get("events")),
        f"status={status} events={len(timeline.get('events') or [])}",
    )

    for path in ("/api/memory/overview", "/api/memory/notes", "/api/memory/dreams", "/api/memory/injected"):
        status, payload = _get(args.base_url, path, token)
        record(f"GET {path}", status == 200, f"status={status} keys={sorted(payload)[:5]}")

    first = _sse(args.base_url, f"/api/runs/{run_id}/events", token, seconds=3.0)
    has_snapshot = any(line.startswith("event: snapshot") for line in first)
    ids = [line.split(":", 1)[1].strip() for line in first if line.startswith("id:")]
    record(
        "SSE 首次连接",
        has_snapshot,
        f"snapshot={has_snapshot} ids={ids[:5]}",
    )

    last_id = ids[-1] if ids else ""
    if last_id:
        second = _sse(
            args.base_url, f"/api/runs/{run_id}/events", token, seconds=2.0, last_id=last_id
        )
        new_ids = [line.split(":", 1)[1].strip() for line in second if line.startswith("id:")]
        dup = [i for i in new_ids if ids and int(i) <= int(last_id)]
        record(
            "SSE Last-Event-ID 续传",
            not dup,
            f"resume_from={last_id} new_ids={new_ids[:5]} duplicates={dup}",
        )
    else:
        record("SSE Last-Event-ID 续传", True, "无新增事件，跳过重复校验")

    _write(args.out, results)
    failed = [r for r in results if not r["ok"]]
    for item in results:
        print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']} — {item['detail']}")
    print(f"\n{len(results) - len(failed)}/{len(results)} 通过；报告：{args.out}")
    return 1 if failed else 0


def _write(path: str, results: list[dict]) -> None:
    lines = [
        "# Control Center 真实服务自检",
        "",
        "由 `python scripts/verify_live_control_center.py` 生成。",
        "记录的是对真实 FastAPI 进程的 HTTP 调用结果，不是静态检查。",
        "",
        "| 检查 | 结果 | 详情 |",
        "| --- | --- | --- |",
    ]
    for item in results:
        lines.append(f"| {item['name']} | `{'PASS' if item['ok'] else 'FAIL'}` | {item['detail']} |")
    lines.append("")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
