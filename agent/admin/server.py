"""FastAPI 控制面：metrics + Magic Link Dashboard。"""

from __future__ import annotations

import threading
import time
from pathlib import Path

_STATIC = Path(__file__).resolve().parent / "static"


def build_app(port: int = 8787):
    """构建 FastAPI app（不起线程），便于 TestClient 覆盖路由。"""
    import uvicorn
    from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Query, Response
    from fastapi.responses import (
        FileResponse,
        HTMLResponse,
        JSONResponse,
        RedirectResponse,
        StreamingResponse,
    )
    from fastapi.staticfiles import StaticFiles

    from agent.admin.auth import (
        build_magic_link,
        cookie_secure_for_base,
        is_operator,
        issue_magic_token,
        operator_hint,
        public_base_url,
        validate_secret,
        verify_magic_token,
    )
    from agent.admin.metrics import snapshot_metrics
    from agent.config import ADMIN_MAGIC_TTL

    # 没有签名密钥就不启动：旧实现会回退到硬编码串，等于人人可登录。
    validate_secret()

    app = FastAPI(title="Tiny QQ Agent Admin", version="0.4.0")
    if _STATIC.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")

    SESSION_COOKIE = "qq_admin_sess"

    def _set_session(resp: Response, qq: str, role: str = "user") -> None:
        token = issue_magic_token(user_qq=qq, role=role)
        secure = cookie_secure_for_base()
        resp.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=ADMIN_MAGIC_TTL,
            httponly=True,
            samesite="none" if secure else "lax",
            secure=secure,
        )

    def require_owner(
        token: str | None = Query(None),
        sess: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    ) -> dict:
        from agent.admin.auth import AuthError, resolve_user

        try:
            return resolve_user(token or sess)
        except AuthError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def require_operator(user: dict = Depends(require_owner)) -> dict:
        """运维面：运行轨迹、指标、插件。普通用户看不到。"""
        if not is_operator(user):
            raise HTTPException(403, operator_hint())
        return user

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/metrics")
    def metrics(_: dict = Depends(require_operator)):
        return snapshot_metrics()

    @app.get("/plugins")
    def plugins(_: dict = Depends(require_operator)):
        try:
            from plugins.loader import get_registry

            return {
                name: {
                    "version": p.version,
                    "description": p.description,
                    "enabled": p.enabled,
                }
                for name, p in get_registry().plugins.items()
            }
        except Exception as e:
            return {"error": str(e)}

    @app.post("/plugins/{name}/reload")
    def reload(name: str, _: dict = Depends(require_operator)):
        from plugins.loader import reload_plugin

        return {"name": name, "ok": reload_plugin(name)}

    @app.get("/harness/runs")
    def harness_runs(_: dict = Depends(require_operator)):
        from agent.harness.trace import list_traces

        return {"runs": list_traces()}

    @app.get("/harness/runs/{run_id}")
    def harness_trace(run_id: str, _: dict = Depends(require_operator)):
        from agent.harness.trace import trace_for

        data = trace_for(run_id)
        if data is None:
            raise HTTPException(404, "run 不存在")
        return data

    # —— 网页聊天（与 QQ 共用 Runtime/Engine/账本）——
    @app.post("/api/chat")
    def chat_send(payload: dict, _: dict = Depends(require_operator)):
        import uuid

        from agent.channel.web import TurnBusyError, start_turn

        body = payload or {}
        text = str(body.get("text") or "").strip()
        session_id = str(body.get("session_id") or "").strip() or uuid.uuid4().hex[:12]
        if not text:
            raise HTTPException(400, "消息为空")
        try:
            run_id = start_turn(session_id, text)
        except TurnBusyError as e:
            raise HTTPException(409, str(e)) from e
        except Exception as e:
            raise HTTPException(500, f"启动失败：{e}") from e
        return {"session_id": session_id, "run_id": run_id}

    @app.get("/api/chat/history")
    def chat_history(session_id: str = Query(...), _: dict = Depends(require_operator)):
        from agent.channel.web import history

        return {"messages": history(session_id)}

    @app.post("/api/chat/reset")
    def chat_reset(payload: dict, _: dict = Depends(require_operator)):
        from agent.channel.web import reset

        body = payload or {}
        reset(str(body.get("session_id") or ""))
        return {"ok": True}

    @app.get("/api/chat/{run_id}")
    def chat_status(run_id: str, _: dict = Depends(require_operator)):
        """轮询兜底：SSE 不可用时靠它取最终回复。"""
        from agent.harness.store import HarnessStore

        run = HarnessStore().load(run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        return {
            "run_id": run.run_id,
            "status": run.status,
            "reply": run.reply,
            "error": run.error,
            "policy": f"{run.policy_name}@{run.policy_version}",
        }

    # —— Run 查询层（R2）：只读，返回后端权威状态；不做前端推导 ——
    def _state_store():
        from agent.orchestrator import get_store

        return get_store()

    @app.get("/api/runs")
    def api_runs(
        limit: int = Query(50, ge=1, le=200),
        _: dict = Depends(require_operator),
    ):
        from agent.state.query import list_runs

        return {"runs": list_runs(limit=limit)}

    @app.get("/api/runs/{run_id}")
    def api_run(run_id: str, _: dict = Depends(require_operator)):
        from agent.state.query import run_bundle

        data = run_bundle(run_id, state_store=_state_store())
        if data is None:
            raise HTTPException(404, "run 不存在")
        return data

    @app.get("/api/runs/{run_id}/state")
    def api_run_state(run_id: str, _: dict = Depends(require_operator)):
        from agent.harness.store import HarnessStore
        from agent.state.query import state_snapshot, task_id_for_session

        run = HarnessStore().load(run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        snapshot = state_snapshot(task_id_for_session(run.session_key), _state_store())
        if snapshot is None:
            return {
                "recorded": False,
                "note": "该 Run 没有 TaskState 记录（旧路径或未启用状态机）",
            }
        return {"recorded": True, **snapshot}

    @app.get("/api/runs/{run_id}/state/history")
    def api_run_state_history(run_id: str, _: dict = Depends(require_operator)):
        from agent.harness.store import HarnessStore
        from agent.state.query import state_history, task_id_for_session

        run = HarnessStore().load(run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        rows = state_history(task_id_for_session(run.session_key), _state_store())
        return {"recorded": bool(rows), "history": rows}

    @app.get("/api/runs/{run_id}/state/diff")
    def api_run_state_diff(
        run_id: str,
        from_version: int = Query(..., alias="from", ge=1),
        to_version: int = Query(..., alias="to", ge=1),
        _: dict = Depends(require_operator),
    ):
        from agent.state.query import run_state_diff

        data = run_state_diff(run_id, from_version, to_version, _state_store())
        if data is None:
            raise HTTPException(404, "run 不存在")
        return data

    @app.get("/api/runs/{run_id}/intents")
    def api_run_intents(run_id: str, _: dict = Depends(require_operator)):
        from agent.harness.store import HarnessStore
        from agent.state.query import map_intents

        run = HarnessStore().load(run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        return {"intents": map_intents(run)}

    @app.get("/api/runs/{run_id}/evidence")
    def api_run_evidence(run_id: str, _: dict = Depends(require_operator)):
        from agent.state.query import run_evidence

        data = run_evidence(run_id)
        if data is None:
            raise HTTPException(404, "run 不存在")
        return data

    @app.get("/api/runs/{run_id}/plans")
    def api_run_plans(run_id: str, _: dict = Depends(require_operator)):
        from agent.state.query import run_plans

        data = run_plans(run_id)
        if data is None:
            raise HTTPException(404, "run 不存在")
        return data

    @app.get("/api/runs/{run_id}/timeline")
    def api_run_timeline(run_id: str, _: dict = Depends(require_operator)):
        """Run Replay 的数据源：合并后的有序事件，只读。"""
        from agent.state.query import run_timeline

        data = run_timeline(run_id, _state_store())
        if data is None:
            raise HTTPException(404, "run 不存在")
        return data

    @app.get("/api/runs/{run_id}/integrity")
    def api_run_integrity(run_id: str, _: dict = Depends(require_operator)):
        """事件完整性：重复/缺号、版本回退、悬空引用、收尾后事件。"""
        from agent.observability.integrity import audit_run

        data = audit_run(run_id, state_store=_state_store())
        if data is None:
            raise HTTPException(404, "run 不存在")
        return data

    @app.get("/api/runs/{run_id}/events")
    def api_run_events(
        run_id: str,
        last_event_id: str | None = Header(None, alias="Last-Event-ID"),
        after: int = Query(0, ge=0),
        _: dict = Depends(require_operator),
    ):
        """SSE：先推一份合并快照，再按 seq 推新增状态事件；支持 Last-Event-ID 续传。"""
        import json as _json

        from agent.harness.store import HarnessStore
        from agent.state.query import task_id_for_session
        from agent.state.stream import iter_event_stream

        run = HarnessStore().load(run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        store = _state_store()
        task_id = task_id_for_session(run.session_key)
        start = after
        if not start and last_event_id and last_event_id.isdigit():
            start = int(last_event_id)

        def _stream():
            for item in iter_event_stream(
                store, task_id=task_id, run_id=run_id, after=start
            ):
                if item["kind"] == "snapshot":
                    yield "event: snapshot\ndata: " + _json.dumps(
                        {"events": item["events"]}, ensure_ascii=False
                    ) + "\n\n"
                elif item["kind"] == "event":
                    payload = {
                        "type": item["type"],
                        "ts": item["ts"],
                        "state_version": item["state_version"],
                        "payload": item["payload"],
                    }
                    yield f"id: {item['id']}\ndata: " + _json.dumps(
                        payload, ensure_ascii=False
                    ) + "\n\n"
                else:
                    yield "event: done\ndata: {}\n\n"

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/memory/overview")
    def api_memory_overview(_: dict = Depends(require_operator)):
        from agent.memory.dreaming import query as memory_query

        return memory_query.overview()

    @app.get("/api/memory/notes")
    def api_memory_notes(
        status: str = Query("", max_length=20),
        limit: int = Query(100, ge=1, le=500),
        cursor: str = Query("", max_length=64),
        _: dict = Depends(require_operator),
    ):
        from agent.memory.dreaming import query as memory_query

        return memory_query.notes(status=status, limit=limit, cursor=cursor)

    @app.get("/api/memory/transcripts")
    def api_memory_transcripts(
        limit: int = Query(50, ge=1, le=500),
        before: str = Query("", max_length=64),
        _: dict = Depends(require_operator),
    ):
        from agent.memory.dreaming import query as memory_query

        return memory_query.transcripts(limit=limit, before_ts=before)

    @app.get("/api/memory/dreams")
    def api_memory_dreams(
        limit: int = Query(30, ge=1, le=200),
        _: dict = Depends(require_operator),
    ):
        from agent.memory.dreaming import query as memory_query

        return memory_query.dreams(limit=limit)

    @app.get("/api/memory/versions")
    def api_memory_versions(
        owner: str = Query(""),
        _: dict = Depends(require_operator),
    ):
        from agent.memory.dreaming import query as memory_query

        return memory_query.versions_view(owner_id=owner)

    @app.get("/api/evaluations")
    def api_evaluations(_: dict = Depends(require_operator)):
        from agent.observability import studio

        return studio.list_evaluations()

    @app.get("/api/system/doctor")
    def api_system_doctor(_: dict = Depends(require_operator)):
        from agent.observability import studio

        return studio.system_doctor()

    @app.get("/api/playground/compare")
    def api_playground_compare(
        tasks: str = Query("", description="逗号分隔的任务 id"),
        _: dict = Depends(require_operator),
    ):
        from agent.observability import studio

        ids = [item.strip() for item in tasks.split(",") if item.strip()]
        return studio.playground_compare(task_ids=ids or None)

    @app.get("/api/memory/representations")
    def api_memory_representations(
        owner: str = Query(""),
        _: dict = Depends(require_operator),
    ):
        from agent.memory.dreaming import query as memory_query

        return memory_query.representations_view(owner_id=owner)

    @app.get("/api/memory/runs/{run_id}")
    def api_memory_run(run_id: str, _: dict = Depends(require_operator)):
        from agent.memory.dreaming import query as memory_query

        return memory_query.run_injection(run_id=run_id)

    @app.post("/api/memory/notes/{note_id}/delete")
    def api_memory_note_delete(note_id: str, _: dict = Depends(require_operator)):
        """删除一条笔记：归档 + 标记受影响 Wiki 页并重建。"""
        from agent.config import MEMORY_DIR
        from agent.memory.dreaming import representations
        from agent.memory.dreaming.notes import NoteStore

        db = MEMORY_DIR / "dreaming.db"
        if not db.is_file():
            raise HTTPException(404, "dreaming.db 不存在")
        store = NoteStore(db)
        note = store.get(note_id)
        if note is None:
            raise HTTPException(404, "note 不存在")
        store.mark(note_id, "ARCHIVED")
        result = representations.delete_propagation(db, note_id)
        return {"archived": note_id, **result}

    @app.get("/api/memory/conflicts")
    def api_memory_conflicts(_: dict = Depends(require_operator)):
        from agent.memory.dreaming import query as memory_query

        return memory_query.conflicts()

    @app.get("/api/memory/diff")
    def api_memory_diff(
        from_version: str = Query(..., alias="from"),
        to_version: str = Query(..., alias="to"),
        _: dict = Depends(require_operator),
    ):
        from agent.memory.dreaming import query as memory_query

        return memory_query.diff_versions(None, from_version, to_version)

    @app.post("/api/memory/transcripts/{event_id}/delete")
    def api_memory_transcript_delete(event_id: str, _: dict = Depends(require_operator)):
        """删除一条原始事件：打墓碑、清内容，并传播到 note 与 Wiki。"""
        from agent.config import MEMORY_DIR
        from agent.memory.dreaming.deletion import delete_event

        db = MEMORY_DIR / "dreaming.db"
        if not db.is_file():
            raise HTTPException(404, "dreaming.db 不存在")
        try:
            return delete_event(db, event_id)
        except KeyError as exc:
            raise HTTPException(404, "event 不存在") from exc

    @app.get("/api/memory/injected")
    def api_memory_injected(_: dict = Depends(require_operator)):
        from agent.memory.dreaming import query as memory_query

        return memory_query.injected()

    @app.get("/api/metrics/runtime")
    def api_runtime_metrics(
        limit: int = Query(50, ge=1, le=500),
        _: dict = Depends(require_operator),
    ):
        """运行时指标：只来自真实事件，未埋点项返回 recorded=False。"""
        from agent.observability.runtime_metrics import collect

        return collect(limit=limit)

    @app.get("/api/policies")
    def api_policies(_: dict = Depends(require_operator)):
        """已注册策略及其版本（冻结用的白名单）。"""
        from agent.policies import registry

        return {"policies": registry.known()}

    # —— 运行轨迹（Run Inspector）——
    @app.get("/api/traces")
    def trace_list(
        limit: int = Query(50, ge=1, le=500),
        _: dict = Depends(require_operator),
    ):
        from agent.observability.trace_store import list_traces

        return {"traces": list_traces(limit=limit)}

    @app.get("/api/traces/{trace_id}")
    def trace_detail(trace_id: str, _: dict = Depends(require_operator)):
        from agent.observability.trace_store import read_trace

        data = read_trace(trace_id)
        if data is None:
            raise HTTPException(404, "trace 不存在")
        return data

    @app.get("/api/traces/{trace_id}/stream")
    def trace_stream(trace_id: str, _: dict = Depends(require_operator)):
        from agent.observability.trace_store import stream_trace

        def _events():
            import json as _json

            try:
                for record in stream_trace(trace_id):
                    yield f"data: {_json.dumps(record, ensure_ascii=False)}\n\n"
            except Exception as e:
                payload = _json.dumps({"type": "stream.error", "error": str(e)})
                yield f"data: {payload}\n\n"
            yield "event: done\ndata: {}\n\n"

        return StreamingResponse(
            _events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/sessions")
    def sessions(_: dict = Depends(require_operator)):
        try:
            from agent.channel.session import SESSIONS

            data = getattr(SESSIONS, "_data", None) or getattr(SESSIONS, "cache", {})
            if isinstance(data, dict):
                return {"count": len(data), "keys": list(data.keys())[:50]}
            return {"count": 0, "keys": []}
        except Exception as e:
            return {"error": str(e)}

    # —— Dashboard ——
    @app.get("/")
    def root():
        return RedirectResponse("/dash")

    SECURITY_HEADERS = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://unpkg.com "
            "https://cdn.tailwindcss.com https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data:; connect-src 'self'; "
            "font-src 'self' data:; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'"
        ),
    }

    def _secure(resp):
        for key, value in SECURITY_HEADERS.items():
            resp.headers[key] = value
        return resp

    @app.get("/dash")
    def dash(token: str | None = Query(None)):
        html_path = _STATIC / "dashboard.html"
        if not html_path.is_file():
            return _secure(HTMLResponse("<h1>dashboard.html missing</h1>", status_code=500))
        if token:
            try:
                data = verify_magic_token(token)
                resp = RedirectResponse("/dash", status_code=302)
                # 必须带上 role：否则 admin 链接落地后被重签成普通用户
                _set_session(
                    resp,
                    str(data.get("qq") or ""),
                    str(data.get("role") or "user"),
                )
                return _secure(resp)
            except Exception:
                # 固定文案：不把签名/过期细节回显给浏览器
                return _secure(
                    HTMLResponse(
                        "<h1>Magic Link 无效或过期</h1>"
                        "<p>请私聊机器人重新发送「打开控制台」。</p>",
                        status_code=401,
                    )
                )
        return _secure(FileResponse(html_path, media_type="text/html"))

    @app.get("/api/me")
    def me(user: dict = Depends(require_owner)):
        from agent.vault.sync import vault_enabled, vault_root
        from agent.vault.index import get_vault_index

        vault = {"enabled": vault_enabled(), "path": None, "stats": {}}
        if vault_enabled():
            vault["path"] = str(vault_root())
            vault["stats"] = get_vault_index().stats()
        return {
            "qq": user.get("qq"),
            "role": user.get("role"),
            "vault": vault,
            "ttl": ADMIN_MAGIC_TTL,
        }

    from agent.admin.crud import build_crud_router

    app.include_router(build_crud_router(require_owner))

    @app.get("/api/magic/issue")
    def issue_link(user: dict = Depends(require_operator)):
        try:
            role = "admin" if is_operator(user) else "user"
            url = build_magic_link(
                user_qq=str(user.get("qq") or ""), port=port, role=role
            )
            return {"url": url, "ttl": ADMIN_MAGIC_TTL}
        except Exception as e:
            raise HTTPException(400, str(e)) from e

    return app


def start_admin_thread(port: int) -> None:
    """构建 app 并起 uvicorn 线程。"""
    from agent.admin.auth import public_host
    from agent.config import ADMIN_BIND, ADMIN_TUNNEL

    app = build_app(port)
    bind = ADMIN_BIND or "127.0.0.1"

    def _run() -> None:
        import uvicorn

        uvicorn.run(app, host=bind, port=port, log_level="warning")

    threading.Thread(target=_run, name="admin-api", daemon=True).start()
    if ADMIN_TUNNEL not in ("off", "0", "false", "no", "none"):
        try:
            from agent.admin.tunnel import start_admin_tunnel_async

            start_admin_tunnel_async(port)
            print("[tunnel] 正在后台建立公网隧道…")
        except Exception as e:
            print(f"[tunnel] 未能启动: {e}")
    lan = public_host()
    print(
        f"[admin] bind={bind}:{port} "
        f"本机 http://127.0.0.1:{port}/dash "
        f"局域网 http://{lan}:{port}/dash "
        f"| 公网地址就绪后「打开控制台」会自动用 https"
    )
    print(
        "[admin] 运维面（运行轨迹/指标/插件）需要 QQ_OWNER_QQ 或 admin 令牌；"
        "本机可用：python -m agent.admin"
    )
