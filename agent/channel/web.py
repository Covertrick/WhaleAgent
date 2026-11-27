"""网页通道：和 QQ 共用 Runtime / Engine / 账本，只是入口不同。

- 会话历史复用 ``channel.session.SESSIONS``（键 ``web:{session_id}``）
- 工具沿用 QQ 白名单，去掉必须由 OneBot 发送的两个
- 一轮在后台线程里执行；请求线程只 ``open_turn`` 拿 run_id 就返回，
  前端再用这个 run_id 订阅 trace SSE，逐步渲染
"""

from __future__ import annotations

import threading
from typing import Any

from agent.channel.context import ChatContext
from agent.channel.prompts import build_system_prompt
from agent.channel.session import SESSIONS
from agent.channel.turn import (
    TurnSpec,
    drain_notices,
    execute_turn,
    open_turn,
)
from agent.harness.runtime import get_runtime
from agent.tools.qq import build_tools

# 需要 OneBot 客户端才能落地，网页通道不暴露
WEB_BLOCKED_TOOLS = frozenset({"send_local_file", "search_and_send_file"})

_LOCK = threading.RLock()
_BUSY: dict[str, bool] = {}


class TurnBusyError(RuntimeError):
    """同一会话上一轮还没跑完。"""


def _safe_session(session_id: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(session_id))
    return (cleaned or "anon")[:64]


def session_key(session_id: str) -> str:
    return f"web:{_safe_session(session_id)}"


def is_busy(session_id: str) -> bool:
    with _LOCK:
        return bool(_BUSY.get(session_key(session_id)))


def history(session_id: str) -> list[dict]:
    return SESSIONS.load(session_key(session_id))


def reset(session_id: str) -> None:
    SESSIONS.clear(session_key(session_id))
    from agent.memory import session_state

    session_state.reset(f"web:{_safe_session(session_id)}")


def web_context(session_id: str, text: str) -> ChatContext:
    return ChatContext(
        user_id=f"web_{_safe_session(session_id)}",
        text=text,
        is_group=False,
        group_id=None,
        nickname="网页用户",
    )


def build_web_spec(
    session_id: str,
    text: str,
    *,
    max_rounds: int = 6,
) -> TurnSpec:
    ctx = web_context(session_id, text)
    tools, handlers = build_tools(ctx)
    allowed = [t for t in tools if t["function"]["name"] not in WEB_BLOCKED_TOOLS]
    handlers = {k: v for k, v in handlers.items() if k not in WEB_BLOCKED_TOOLS}
    from agent.memory import session_state

    session_state.ingest(f"web:{_safe_session(session_id)}", text)
    system = build_system_prompt(ctx)
    block = session_state.render_block(f"web:{_safe_session(session_id)}")
    if block:
        system = f"{system}\n\n{block}"
    return TurnSpec(
        channel="web",
        user_id=ctx.user_id,
        group_id=None,
        text=text,
        active_request=text,
        history=history(session_id),
        tools=allowed,
        handlers=handlers,
        system=system,
        max_rounds=max_rounds,
    )


def start_turn(session_id: str, text: str, *, max_rounds: int = 6) -> str:
    """开一轮，立刻返回 run_id；真正的模型循环在后台线程里跑。"""
    key = session_key(session_id)
    with _LOCK:
        if _BUSY.get(key):
            raise TurnBusyError("上一条还在跑，稍等一下")
        _BUSY[key] = True
    try:
        spec = build_web_spec(session_id, text, max_rounds=max_rounds)
        run = open_turn(spec)
    except Exception:
        with _LOCK:
            _BUSY[key] = False
        raise
    SESSIONS.append(key, "user", text)
    threading.Thread(
        target=_run_turn,
        args=(run, spec, key),
        name=f"web-turn-{run.run_id}",
        daemon=True,
    ).start()
    return run.run_id


def _run_turn(run: Any, spec: TurnSpec, key: str) -> None:
    reply = ""
    try:
        with get_runtime().activate(run):
            reply = execute_turn(run, spec)
            notices = drain_notices("web", spec.user_id, None)
            if notices:
                reply = "\n".join(notices) + "\n" + reply
    except Exception as e:  # 线程里不能把异常抛给请求方
        reply = f"（这轮执行失败：{e}）"
    finally:
        with _LOCK:
            _BUSY[key] = False
    SESSIONS.append(key, "assistant", reply or "（空回复）")
