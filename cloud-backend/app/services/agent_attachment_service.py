"""会话附件：不可变存储 + 供 agent 按需读取的工具。

设计参考 DSH attachment：通用文件字节不进模型上下文，只给确定性 handle；
模型用 read 工具分段读取。图片仍走现有视觉链路。
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.agent_attachment import AgentAttachment

ALLOWED = {".pdf", ".docx", ".xlsx", ".csv", ".txt", ".md", ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
MAX_BYTES = 25 * 1024 * 1024


def _scope(stmt, *, user_id: int, project_id: int | None, conversation_id: str):
    stmt = stmt.where(
        AgentAttachment.user_id == int(user_id),
        AgentAttachment.conversation_id == conversation_id,
    )
    if project_id is not None:
        stmt = stmt.where(AgentAttachment.project_id == int(project_id))
    return stmt


async def store_attachment(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int | None,
    conversation_id: str,
    filename: str,
    data: bytes,
) -> AgentAttachment:
    name = str(filename or "attachment").replace("\\", "/").split("/")[-1][:200]
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED:
        raise ValueError(f"暂不支持的附件格式：{ext or '无扩展名'}")
    if not data:
        raise ValueError("附件为空")
    if len(data) > MAX_BYTES:
        raise ValueError("附件超过 10MB")
    digest = hashlib.sha256(data).hexdigest()
    root = settings.upload_dir / "agent_attachments" / str(int(user_id))
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{digest[:20]}{ext}"
    if not path.exists():
        path.write_bytes(data)

    meta = await _metadata(name, ext, data)
    row = AgentAttachment(
        user_id=int(user_id),
        project_id=int(project_id) if project_id is not None else None,
        conversation_id=conversation_id[:64],
        filename=name, ext=ext, size=len(data), sha256=digest,
        storage_path=str(path), meta_json=meta,
    )
    db.add(row)
    await db.flush()
    return row


async def _metadata(name: str, ext: str, data: bytes) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    try:
        if ext == ".xlsx":
            from openpyxl import load_workbook

            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            meta["sheets"] = [
                {"name": ws.title, "max_row": ws.max_row, "max_column": ws.max_column}
                for ws in wb.worksheets
            ]
        elif ext == ".pdf":
            from pypdf import PdfReader

            meta["pages"] = len(PdfReader(io.BytesIO(data)).pages)
        elif ext == ".docx":
            from docx import Document

            doc = Document(io.BytesIO(data))
            meta["paragraphs"] = len(doc.paragraphs)
            meta["tables"] = len(doc.tables)
    except Exception:  # noqa: BLE001 —— 元数据失败不影响附件保存
        pass
    return meta


async def get_attachment(
    db: AsyncSession, attachment_id: int, *, user_id: int,
    project_id: int | None, conversation_id: str,
) -> AgentAttachment | None:
    row = (await db.execute(_scope(
        select(AgentAttachment).where(AgentAttachment.id == int(attachment_id)),
        user_id=user_id, project_id=project_id, conversation_id=conversation_id,
    ))).scalars().first()
    return row


def handle_text(row: AgentAttachment) -> str:
    meta = json.dumps(row.meta_json or {}, ensure_ascii=False)[:400]
    return (
        f"【附件句柄】{row.filename}｜id={row.id}｜{row.size}B｜"
        f"sha256={row.sha256[:12]}｜path={row.storage_path}｜meta={meta}\n"
        f"这是当前会话的不可变附件。调用 attachment_* 时必须使用 id={row.id}（见上方），不要向用户追问编号；不要假设内容或版式，按需读取。"
    )


def _read_data(row: AgentAttachment) -> bytes:
    return Path(row.storage_path).read_bytes()


async def read_text(
    row: AgentAttachment, *, offset: int = 0, limit: int = 4000,
) -> dict[str, Any]:
    data = _read_data(row)
    ext = row.ext
    if ext == ".pdf":
        from app.services.document_extract import _extract_pdf_blocks

        parsed = _extract_pdf_blocks(data)
        text = parsed["text"]
    elif ext == ".docx":
        from app.services.document_extract import _extract_docx_text

        text = _extract_docx_text(data)
    elif ext in (".xlsx", ".csv"):
        from app.services.document_extract import _extract_xlsx_blocks

        text = _extract_xlsx_blocks(data)["text"] if ext == ".xlsx" else data.decode(
            "utf-8", errors="replace")
    else:
        text = data.decode("utf-8", errors="replace")
    chunk = text[offset:offset + limit]
    return {
        "text": chunk,
        "offset": offset,
        "total_chars": len(text),
        "truncated": offset + limit < len(text),
    }


async def read_table(
    row: AgentAttachment, *, sheet: str = "", start_row: int = 1, end_row: int = 40,
) -> dict[str, Any]:
    if row.ext != ".xlsx":
        raise ValueError("只有 xlsx 附件可以按表格读取")
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(_read_data(row)), data_only=True)
    ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.worksheets[0]
    start_row = max(1, int(start_row or 1))
    end_row = min(int(end_row or 40), start_row + 199)
    rows: list[dict[str, Any]] = []
    for r in range(start_row, min(end_row, ws.max_row) + 1):
        cells = {}
        for c in range(1, min(ws.max_column, 20) + 1):
            value = ws.cell(r, c).value
            if value not in (None, ""):
                cells[f"{c}"] = str(value)[:500]
        if cells:
            rows.append({"row": r, "cells": cells})
    merged = [str(item) for item in ws.merged_cells.ranges][:80]
    return {
        "sheet": ws.title,
        "sheets": wb.sheetnames,
        "start_row": start_row,
        "end_row": min(end_row, ws.max_row),
        "rows": rows,
        "merged_ranges": merged,
        "note": "合并单元格左上值需人工向下/向右归属；不要假设一行一条记录。",
    }


async def search(row: AgentAttachment, query: str, limit: int = 8) -> dict[str, Any]:
    text_result = await read_text(row, offset=0, limit=200000)
    needle = str(query or "").strip().lower()
    hits = []
    if needle:
        for match in re.finditer(re.escape(needle), text_result["text"].lower()):
            start = max(0, match.start() - 120)
            hits.append(text_result["text"][start:match.end() + 240])
            if len(hits) >= limit:
                break
    return {"query": query, "hits": hits, "total_chars": text_result["total_chars"]}


async def view_image(row: AgentAttachment) -> dict[str, Any]:
    """让模型按需看图：返回水印 OCR + 通用画面观察，不写业务表。"""
    if row.ext not in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}:
        raise ValueError("这个附件不是图片")
    data = _read_data(row)
    watermark = {}
    try:
        from app.services.watermark_ocr import recognize_watermark

        watermark = await recognize_watermark(data)
    except Exception:  # noqa: BLE001
        watermark = {"available": False}
    observation = ""
    try:
        from app.services import model_gateway

        observation = await model_gateway.observe_image(
            data, content_type="image/jpeg",
        )
    except Exception as exc:  # noqa: BLE001
        observation = f"（视觉观察不可用：{type(exc).__name__}）"
    return {"watermark": watermark, "observation": observation}
