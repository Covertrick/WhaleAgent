"""只读预览服务器：没有 FastAPI 时也能跑 `/dash` 与所有只读 API。

    python -m agent.admin.preview --port 8788

- 复用 `agent.state.query` / `agent.memory.dreaming.query`，与正式服务同源；
- 仅绑定 127.0.0.1，**不做鉴权、只提供 GET**，用于本机验收与截图；
- SSE `/api/runs/{id}/events` 与正式服务共用 `iter_event_stream`。
"""

from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

STATIC = Path(__file__).resolve().parent / "static" / "dashboard.html"
API_PREFIX = "/api/"


def _json(handler: BaseHTTPRequestHandler, payload: dict, status: int = 200) -> None:
    body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _fail(handler: BaseHTTPRequestHandler, status: int, message: str) -> None:
    _json(handler, {"error": message}, status=status)


def _store():
    from agent.orchestrator import get_store

    return get_store()


class Handler(BaseHTTPRequestHandler):
    server_version = "WhaleAgentPreview/1.0"

    def log_message(self, fmt: str, *args) -> None:  # 安静
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path in ("/", "/dash", "/index.html"):
            return self._dashboard()
        if path == "/health":
            return _json(self, {"ok": True, "preview": True})
        if path.startswith(API_PREFIX):
            try:
                return self._api(path, query)
            except Exception as exc:  # 只读接口：错误也返回 JSON
                return _fail(self, 500, f"{type(exc).__name__}: {exc}")
        return _fail(self, 404, "not found")

    def _dashboard(self) -> None:
        if not STATIC.is_file():
            return _fail(self, 404, "dashboard.html 不存在")
        body = STATIC.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # —— 只读 API ——
    def _api(self, path: str, query: dict) -> None:
        from agent.state import query as q

        parts = [p for p in path[len(API_PREFIX):].split("/") if p]
        store = _store()

        if parts == ["runs"]:
            limit = int((query.get("limit") or ["50"])[0])
            return _json(self, {"runs": q.list_runs(limit=limit)})
        if parts == ["memory", "overview"]:
            from agent.memory.dreaming import query as mq

            return _json(self, mq.overview())
        if parts and parts[0] == "memory":
            from agent.memory.dreaming import query as mq

            if parts[1] == "notes":
                return _json(self, mq.notes(status=(query.get("status") or [""])[0]))
            if parts[1] == "transcripts":
                return _json(self, mq.transcripts())
            if parts[1] == "dreams":
                return _json(self, mq.dreams())
            if parts[1] == "injected":
                return _json(self, mq.injected())
            return _fail(self, 404, "unknown memory endpoint")

        if parts[0] != "runs" or len(parts) < 2:
            return _fail(self, 404, "unknown endpoint")
        run_id = parts[1]
        sub = parts[2] if len(parts) > 2 else ""

        if not sub:
            bundle = q.run_bundle(run_id, state_store=store)
            if bundle is None:
                return _fail(self, 404, "run 不存在")
            return _json(self, bundle)
        if sub == "state" and len(parts) == 3:
            from agent.harness.store import HarnessStore

            run = HarnessStore().load(run_id)
            if run is None:
                return _fail(self, 404, "run 不存在")
            snap = q.state_snapshot(q.task_id_for_session(run.session_key), store)
            if snap is None:
                return _json(self, {"recorded": False, "note": "该 Run 没有 TaskState 记录"})
            return _json(self, {"recorded": True, **snap})
        if sub == "state" and parts[3] == "history":
            from agent.harness.store import HarnessStore

            run = HarnessStore().load(run_id)
            if run is None:
                return _fail(self, 404, "run 不存在")
            rows = q.state_history(q.task_id_for_session(run.session_key), store)
            return _json(self, {"recorded": bool(rows), "history": rows})
        if sub == "state" and parts[3] == "diff":
            try:
                frm = int((query.get("from") or ["1"])[0])
                to = int((query.get("to") or ["2"])[0])
            except ValueError:
                return _fail(self, 400, "from/to 必须是整数")
            data = q.run_state_diff(run_id, frm, to, store)
            if data is None:
                return _fail(self, 404, "run 不存在")
            return _json(self, data)
        if sub == "evidence":
            data = q.run_evidence(run_id)
            if data is None:
                return _fail(self, 404, "run 不存在")
            return _json(self, data)
        if sub == "plans":
            data = q.run_plans(run_id)
            if data is None:
                return _fail(self, 404, "run 不存在")
            return _json(self, data)
        if sub == "intents":
            from agent.harness.store import HarnessStore

            run = HarnessStore().load(run_id)
            if run is None:
                return _fail(self, 404, "run 不存在")
            return _json(self, {"intents": q.map_intents(run)})
        if sub == "timeline":
            data = q.run_timeline(run_id, store)
            if data is None:
                return _fail(self, 404, "run 不存在")
            return _json(self, data)
        if sub == "events":
            return self._sse(run_id, query, store)
        return _fail(self, 404, "unknown endpoint")

    def _sse(self, run_id: str, query: dict, store) -> None:
        from agent.harness.store import HarnessStore
        from agent.state.query import task_id_for_session
        from agent.state.stream import iter_event_stream

        run = HarnessStore().load(run_id)
        if run is None:
            return _fail(self, 404, "run 不存在")
        after = int((query.get("after") or ["0"])[0])
        header = self.headers.get("Last-Event-ID")
        if not after and header and header.isdigit():
            after = int(header)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            for item in iter_event_stream(
                store,
                task_id=task_id_for_session(run.session_key),
                run_id=run_id,
                after=after,
                idle_limit=5,
                poll_sleep=0.2,
            ):
                if item["kind"] == "snapshot":
                    chunk = "event: snapshot\ndata: " + json.dumps(
                        {"events": item["events"]}, ensure_ascii=False, default=str
                    )
                elif item["kind"] == "event":
                    chunk = (
                        f"id: {item['id']}\ndata: "
                        + json.dumps(
                            {
                                "type": item["type"],
                                "ts": item["ts"],
                                "state_version": item["state_version"],
                                "payload": item["payload"],
                            },
                            ensure_ascii=False,
                            default=str,
                        )
                    )
                else:
                    chunk = "event: done\ndata: {}"
                self.wfile.write((chunk + "\n\n").encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return


def serve(port: int = 8788, bind: str = "127.0.0.1") -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((bind, port), Handler)
    server.daemon_threads = True
    return server


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--bind", default="127.0.0.1")
    args = parser.parse_args()
    server = serve(args.port, args.bind)
    print(f"WhaleAgent preview: http://{args.bind}:{server.server_address[1]}/dash")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
