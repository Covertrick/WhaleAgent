"""QQ 频道入口。

打开 Run 后选定一次 Policy 并冻结，再进入同一个 Engine。
项目资料协同用 EGAA，其它消息用 ReAct。两条路径都只注入 tools.qq。
冻结评测不经过本入口，见 evals.statebench。

本轮的执行细节在 ``agent.channel.turn``，与 Web 通道共用。
"""

from __future__ import annotations

from agent.application.workflow import project_sync_requested
from agent.channel.context import ChatContext
from agent.channel.prompts import build_system_prompt
from agent.channel.turn import TurnSpec, drain_notices, execute_turn, open_turn
from agent.channel.trust import wrap_untrusted
from agent.search import extract_urls, fetch_urls_from_text
from agent.tools.qq import build_tools


def _user_content_with_pages(text: str) -> str:
    """用户话里带链接时预取正文，省一轮工具往返，也避免模型空口编。"""
    text = text or ""
    if not extract_urls(text):
        return text
    print(f"[fetch] 预取链接… {extract_urls(text)}")
    pages = fetch_urls_from_text(text)
    if not pages:
        return text
    block = wrap_untrusted("fetched_pages", pages, max_len=10000)
    return (
        f"{text}\n\n"
        f"（系统已打开上述链接，正文如下；请据此分析/总结，勿编造）\n"
        f"{block}"
    )


def run_qq_agent(
    *,
    ctx: ChatContext,
    history: list[dict],
    max_rounds: int = 6,
) -> str:
    """用主 agent_loop 处理一条 QQ 消息，返回最终回复文本。"""
    group_id = ctx.group_id if ctx.is_group else None
    tools, handlers = build_tools(ctx)
    from agent.memory import session_state

    session_key = f"qq:{ctx.user_id}:{group_id or 'private'}"
    session_state.ingest(session_key, ctx.text or "")
    system = build_system_prompt(ctx)
    state_block = session_state.render_block(session_key)
    if state_block:
        system = f"{system}\n\n{state_block}"
    spec = TurnSpec(
        channel="qq",
        user_id=ctx.user_id,
        group_id=group_id,
        text=_user_content_with_pages(ctx.text),
        active_request=ctx.text or "",
        history=list(history),
        tools=tools,
        handlers=handlers,
        system=system,
        max_rounds=max_rounds,
        project_sync=project_sync_requested(ctx.text),
    )

    # 上次崩溃留下的 UNKNOWN 说明，先讲给用户
    pending = drain_notices("qq", ctx.user_id, group_id)
    run = open_turn(spec)
    text = execute_turn(run, spec)
    # 本轮工具若进入 UNKNOWN，说明在 finish 前已写入 session
    pending.extend(drain_notices("qq", ctx.user_id, group_id))
    if pending:
        text = "\n".join(pending) + "\n" + text
    return text
