"""会话回读工具。"""
from __future__ import annotations

import json

from app.services import agent_session_events as _session_events
from app.services.agent_tool_base import ToolContext, ok as _ok


async def _session_search(ctx: ToolContext, args: dict) -> dict:

    from app.services import agent_session_events as _session_events

    conversation_id = (ctx.conversation_id or "").strip()
    if not conversation_id:
        return _ok("这次对话还没有可回读的会话记录。")
    events = await _session_events.load_events(
        ctx.db, user_id=int(ctx.user.id), project_id=ctx.project_id,
        conversation_id=conversation_id,
    )
    hits = _session_events.search_events(events, str(args.get("query") or ""), limit=8)
    if not hits:
        return _ok("本次会话里没找到相关内容；我不会去别的会话里翻。")
    lines = [f"seq {item['seq']}｜{item['type']}｜来源={item['source']}：{item['text']}"
             for item in hits]
    return _ok("本次会话里找到这些记录：\n" + "\n".join(lines), data={"hits": hits})


async def _session_get(ctx: ToolContext, args: dict) -> dict:

    from app.services import agent_session_events as _session_events

    conversation_id = (ctx.conversation_id or "").strip()
    if not conversation_id:
        return _ok("这次对话还没有可回读的会话记录。")
    try:
        seq = int(args.get("seq"))
    except (TypeError, ValueError):
        return _ok("请给出要查看的记录序号（seq）。")
    events = await _session_events.load_events(
        ctx.db, user_id=int(ctx.user.id), project_id=ctx.project_id,
        conversation_id=conversation_id,
    )
    item = next((event for event in events if event.seq == seq), None)
    if item is None:
        return _ok("本次会话里没有这个序号的记录。")
    return _ok(
        f"seq {item.seq}｜{item.type}｜来源={item.source_kind}："
        + json.dumps(item.data_json, ensure_ascii=False)[:1600],
    )
