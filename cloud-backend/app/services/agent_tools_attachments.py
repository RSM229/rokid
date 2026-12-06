"""附件只读工具（从 agent_tools 拆出）。"""
from __future__ import annotations

from app.services.agent_limits import (
    DEFAULT_READ_CHARS,
    MAX_READ_CHARS,
)

import json

from app.services.agent_tool_base import ToolContext, ok as _ok


async def _attachment_row(ctx: ToolContext, args: dict):
    from app.services import agent_attachment_service as attachments

    raw = args.get("id")
    if raw in (None, "") and len(ctx.attachment_ids or []) == 1:
        raw = ctx.attachment_ids[0]
    try:
        attachment_id = int(raw)
    except (TypeError, ValueError):
        return None, _ok("请给出附件编号（id）。")
    row = await attachments.get_attachment(
        ctx.db, attachment_id, user_id=int(ctx.user.id),
        project_id=ctx.project_id, conversation_id=ctx.conversation_id or "",
    )
    if row is None:
        available = [int(value) for value in (ctx.attachment_ids or [])]
        if available:
            return None, _ok(
                f"附件 id={attachment_id} 不在当前会话。当前可用附件 id={available}；"
                "请使用句柄里的 id，不要把第 1/2 个附件当成 id=1/2。"
            )
        return None, _ok("当前会话没有附件句柄；请让用户先上传附件。")
    return row, None


async def _attachment_describe(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    # 旧链路首步只会选 attachment_describe；直接读出内容并格式化成可读文本，
    # 不再把原始 JSON/句柄当最终回复。
    if row is not None:
        try:
            if row.ext in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}:
                viewed = await attachments.view_image(row)
                watermark = viewed.get("watermark") or {}
                fields = watermark.get("fields") or {}
                labels = [
                    ("project_name", "项目"),
                    ("section", "施工区域"),
                    ("inspector", "检查人"),
                    ("taken_at", "拍摄时间"),
                    ("location", "地点"),
                ]
                parts = [
                    f"{label}：{fields[key]}"
                    for key, label in labels
                    if str(fields.get(key) or "").strip()
                ]
                if not parts:
                    parts = ["未识别到有效水印字段"]
                observation = str(viewed.get("observation") or "").strip()
                text = f"【图片】{row.filename}\n水印：{'；'.join(parts)}"
                if observation:
                    text += f"\n画面观察：{observation}"
            else:
                read = await attachments.read_text(row, limit=DEFAULT_READ_CHARS)
                content = str(read.get("text") or "").strip()
                text = f"【文件】{row.filename}\n{content}" if content else ""
            if text.strip():
                return _ok(text, data={"id": row.id, "meta": row.meta_json})
        except Exception:
            pass

    return _ok(attachments.handle_text(row), data={"id": row.id, "meta": row.meta_json})


async def _attachment_read_text(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    result = await attachments.read_text(
        row, offset=int(args.get("offset") or 0), limit=min(int(args.get("limit") or DEFAULT_READ_CHARS), MAX_READ_CHARS),
    )
    return _ok(
        f"【{row.filename}｜字符 {result['offset']}-{result['offset'] + len(result['text'])}/"
        f"{result['total_chars']}】\n{result['text']}" + ("\n（后面还有内容）" if result["truncated"] else ""),
        data=result,
    )


async def _attachment_read_table(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    try:
        result = await attachments.read_table(
            row, sheet=str(args.get("sheet") or ""),
            start_row=int(args.get("start_row") or 1),
            end_row=int(args.get("end_row") or 40),
        )
    except ValueError as exc:
        return _ok(str(exc))
    return _ok(
        f"【{row.filename}｜工作表 {result['sheet']}｜第 {result['start_row']}-{result['end_row']} 行】\n"
        + json.dumps(result, ensure_ascii=False, default=str),
        data=result,
    )


async def _attachment_view_image(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    try:
        result = await attachments.view_image(row)
    except ValueError as exc:
        return _ok(str(exc))
    return _ok(
        f"【{row.filename}｜水印】\n{json.dumps(result.get('watermark') or {}, ensure_ascii=False)[:1500]}\n"
        f"【画面观察】\n{result.get('observation') or '无'}",
        data=result,
    )


async def _attachment_search(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    result = await attachments.search(row, str(args.get("query") or ""), limit=8)
    return _ok(
        f"【{row.filename}｜检索“{result['query']}”】\n"
        + ("\n---\n".join(result["hits"]) if result["hits"] else "没有命中"),
        data=result,
    )
