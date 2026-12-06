"""提案类工具（从 agent_tools 拆出）。"""
from __future__ import annotations

from app.services.agent_tool_base import ToolContext, ok as _ok


async def _proposal_create_hazard(ctx: ToolContext, args: dict) -> dict:
    from app.models.agent_proposal import AgentProposal

    description = str(args.get("description") or "").strip()
    if not description:
        return _ok("缺少隐患描述。")
    attachment_ids = [
        int(value) for value in (args.get("attachment_ids") or [])
        if str(value).isdigit() and int(value) in getattr(ctx, "read_attachment_ids", set())
    ]
    if not attachment_ids:
        # 模型漏填/本轮没重读时，用会话附件里的图片兜底，保证隐患有取证影像。
        from sqlalchemy import select

        from app.models.agent_attachment import AgentAttachment

        candidates = set(getattr(ctx, "attachment_ids", []) or [])
        if candidates:
            rows = (await ctx.db.execute(
                select(AgentAttachment).where(AgentAttachment.id.in_(candidates))
            )).scalars().all()
            attachment_ids = [
                int(row.id) for row in rows
                if str(getattr(row, "filename", "")).lower().endswith(
                    (".jpg", ".jpeg", ".png", ".webp", ".heic")
                )
            ][:3]
    row = AgentProposal(
        user_id=int(ctx.user.id), project_id=ctx.project_id,
        conversation_id=str(ctx.conversation_id or ""), request_id="",
        kind="hazard", status="draft",
        payload_json={
            "description": description,
            "section": str(args.get("section") or ""),
            "location": str(args.get("location") or ""),
            "attachment_ids": attachment_ids,
        },
    )
    ctx.db.add(row)
    await ctx.db.flush()
    return _ok(
        f"发现隐患候选：{description}。确认后才会创建隐患记录。",
        proposal={"id": row.id, "kind": "hazard", "payload": row.payload_json},
    )
