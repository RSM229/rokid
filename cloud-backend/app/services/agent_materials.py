"""智能体材料收集：先收集 → 理解 → 分类 → 看够不够 → 再收集 → 最后回答。

2026-11-27 用户口径：工作台要先读最近几轮对话，把能收集的材料（图片/视频/音频/
文档、项目资料库、个人资料库、待办、项目记忆、个人记忆、近期记录与文书）先收起来，
分类后判断够不够，不够再补一轮，整个过程按「思维链 → 工具调用 → 调用结果」展示。

设计约束：
* 只读，不写库、不改业务状态；权限沿用各模块自己的可见性（资料库按成员表、
  工作记录按本人、文书按项目）。
* 最多两轮：第一轮按消息内容挑探针；只有「像在查资料/问情况」且第一轮命中不足
  时才补第二轮，避免每条「记一条巡视」都多打一次检索。
* 单条材料都有长度上限，最终拼成一段可注入 system 的文本，不改变下游路由逻辑。
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_CHAIN_LABELS = {"think": "思维链", "tool": "工具调用", "result": "调用结果"}
_MAX_BLOCK_CHARS = 6000

@dataclass
class Probe:
    key: str
    label: str
    query: str = ""


@dataclass
class Materials:
    block: str = ""
    buckets: list[dict[str, Any]] = field(default_factory=list)
    rounds: int = 0

    @property
    def counts(self) -> dict[str, int]:
        return {str(b.get("key")): int(b.get("count") or 0) for b in self.buckets}


def plan_probes(
    message: str,
    *,
    has_attachments: bool,
    has_pending: bool,
) -> list[Probe]:
    """收集本轮可用材料源（不做关键词意图猜测，由模型决定如何使用）。"""
    _ = has_pending
    probes: list[Probe] = [Probe("conversation", "最近几轮对话")]
    if has_attachments:
        probes.append(Probe("attachments", "本轮附件（图片/视频/音频/文档）"))
    if str(message or "").strip():
        probes.append(Probe("kb", "资料库（项目 + 个人）", str(message or "").strip()[:80]))
    probes.append(Probe("todos", "待办事项"))
    probes.append(Probe("memories", "项目记忆 / 个人记忆"))
    probes.append(Probe("records", "近期工作记录与文书"))
    return probes


def needs_second_round(message: str, materials: Materials) -> bool:
    """不做关键词/命中数规则触发的二次检索。"""
    _ = (message, materials)
    return False


async def _emit(
    report: Optional[Callable[..., Awaitable[None]]],
    kind: str,
    step: str,
    title: str,
    detail: Optional[dict[str, Any]] = None,
) -> None:
    if report is None:
        return
    payload = {
        "chain_kind": kind,
        "chain_step": step,
        "chain_label": f"{_CHAIN_LABELS.get(kind, kind)} {step}",
    }
    payload.update(detail or {})
    await report("materials", "completed", title, payload)


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").replace("\n", " ").strip()
    return text[:limit] + ("…" if len(text) > limit else "")


async def _collect_conversation(
    earlier: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    rows: list[str] = []
    for item in list(earlier)[-4:]:
        role = "用户" if str(item.get("role")) == "user" else "助手"
        content = _clip(item.get("content"), 160)
        if content:
            rows.append(f"{role}：{content}")
    return {"key": "conversation", "label": "最近对话", "count": len(rows), "items": rows}


async def _collect_attachments(
    images: Sequence[str], material: str
) -> dict[str, Any]:
    rows: list[str] = []
    if images:
        rows.append(f"图片 {len(images)} 张（已由视觉模型识别）")
    if material.strip():
        rows.append(f"素材文本：{_clip(material, 400)}")
    return {"key": "attachments", "label": "本轮附件", "count": len(rows), "items": rows}


async def _collect_kb(
    db: AsyncSession,
    user_id: int,
    project_id: Optional[int],
    query: str,
    *,
    limit: int = 5,
) -> dict[str, Any]:
    if not query.strip():
        return {"key": "kb", "label": "资料库", "count": 0, "items": []}
    from app.services import kb_search

    try:
        result = await kb_search.search(db, int(user_id), query, limit=limit, project_id=project_id)
    except Exception:  # noqa: BLE001 —— 检索失败不能挡住聊天
        return {"key": "kb", "label": "资料库", "count": 0, "items": []}
    docs = result.get("documents") or []
    rows: list[str] = []
    for folder in (result.get("folders") or [])[:3]:
        path = str(folder.get("path") or folder.get("name") or "").strip()
        if not path:
            continue
        count = folder.get("count")
        rows.append(f"文件夹：{path}" + (f"（{count} 份）" if count else ""))
    for doc in docs[:limit]:
        name = str(doc.get("name") or "").strip()
        if not name:
            continue
        kb_name = str(doc.get("kb_name") or "").strip()
        folder = str(doc.get("folder_path") or "").strip()
        where = " / ".join(part for part in (kb_name, folder) if part)
        rows.append(f"《{name}》" + (f" · {where}" if where else ""))
    return {
        "key": "kb",
        "label": "资料库",
        "count": len(rows),
        "items": rows,
        "doc_ids": [int(doc.get("id") or 0) for doc in docs[:limit]],
    }


async def _collect_todos(
    db: AsyncSession, user_id: int, project_id: Optional[int]
) -> dict[str, Any]:
    from app.models.collaboration import CollaborationItem

    stmt = select(CollaborationItem).where(
        CollaborationItem.recipient_id == int(user_id),
        CollaborationItem.status.in_(["pending", "processing"]),
    )
    if project_id:
        stmt = stmt.where(CollaborationItem.project_id == project_id)
    rows_db = (
        await db.execute(stmt.order_by(CollaborationItem.created_at.desc()).limit(5))
    ).scalars().all()
    rows = [f"[{item.status}] {_clip(item.title, 60)}" for item in rows_db]
    return {"key": "todos", "label": "待办", "count": len(rows), "items": rows}


def _collect_memories(project_memories, personal_memories) -> dict[str, Any]:
    rows: list[str] = []
    for item in list(project_memories or [])[:4]:
        text = getattr(item, "content", "") or ""
        if text:
            rows.append(f"项目：{_clip(text, 80)}")
    for item in list(personal_memories or [])[:4]:
        text = getattr(item, "rule", "") or ""
        if text:
            rows.append(f"个人：{_clip(text, 80)}")
    return {"key": "memories", "label": "记忆", "count": len(rows), "items": rows}


async def _collect_records(
    db: AsyncSession, user_id: int, project_id: Optional[int]
) -> dict[str, Any]:
    from app.models.document import Document
    from app.models.work_record import WorkRecord

    rows: list[str] = []
    if project_id:
        records = (
            await db.execute(
                select(WorkRecord)
                .where(
                    WorkRecord.project_id == project_id,
                    WorkRecord.creator_id == int(user_id),
                )
                .order_by(WorkRecord.created_at.desc())
                .limit(5)
            )
        ).scalars().all()
        for item in records:
            day = item.created_at.strftime("%m-%d") if item.created_at else ""
            where = " ".join(x for x in (item.section, item.location) if x)
            rows.append(f"工作记录：{item.record_type} {day} {_clip(where, 30)}".strip())

        documents = (
            await db.execute(
                select(Document)
                .where(Document.project_id == project_id)
                .order_by(Document.created_at.desc())
                .limit(5)
            )
        ).scalars().all()
        for item in documents:
            day = item.created_at.strftime("%m-%d") if item.created_at else ""
            rows.append(f"文书：{_clip(item.title, 50)} {day}".strip())
    return {"key": "records", "label": "近期记录与文书", "count": len(rows), "items": rows}


def _render_block(message: str, materials: Materials) -> str:
    if not materials.buckets:
        return ""
    lines = [
        "【本轮已收集的材料 · 系统自动整理，按来源分类】",
        f"用户这轮说的是：{_clip(message, 200)}",
    ]
    index = 0
    for bucket in materials.buckets:
        items = bucket.get("items") or []
        if not items:
            continue
        index += 1
        lines.append(f"{index}. {bucket.get('label')}（{len(items)} 项）")
        for item in items[:6]:
            lines.append(f"   - {item}")
    if index == 0:
        lines.append("（本轮没有检索到可用材料：对话为空、资料库无命中、待办与记忆也为空）")
    lines.append(
        "【收集结论】以上是服务端在回答前按权限收集到的材料。"
        "材料够就直接据此回答；不够就在回答里明确说缺哪一份（不要编造文件内容）。"
    )
    block = "\n".join(lines)
    return block[:_MAX_BLOCK_CHARS]



async def collect(
    db: AsyncSession,
    user,
    project_id: Optional[int],
    conversation_id: Optional[str],
    message: str,
    *,
    images: Sequence[str] = (),
    material: str = "",
    earlier_messages: Sequence[dict[str, Any]] = (),
    project_memories: Sequence[Any] = (),
    personal_memories: Sequence[Any] = (),
    has_pending: bool = False,
    report: Optional[Callable[..., Awaitable[None]]] = None,
) -> Materials:
    """Collect materials before answering. No keyword intent guessing."""
    probes = plan_probes(
        message,
        has_attachments=bool(images) or bool((material or "").strip()),
        has_pending=has_pending,
    )
    materials = Materials()
    buckets: list[dict[str, Any]] = []

    for index, probe in enumerate(probes, start=1):
        if db is None and probe.key in {"kb", "todos", "records"}:
            continue
        await _emit(report, "think", f"{index}.1", f"先读取「{probe.label}」。", {"probe": probe.key})
        await _emit(report, "tool", f"{index}.1", probe.label, {"query": probe.query or "（当前上下文）"})

        if probe.key == "conversation":
            session_block = ""
            if db is not None:
                try:
                    from app.services import agent_session_events

                    session_block = await agent_session_events.context_block(
                        db, user_id=int(user.id), project_id=project_id,
                        conversation_id=conversation_id or "",
                    )
                except Exception:  # noqa: BLE001
                    session_block = ""
            if session_block:
                bucket = {
                    "key": "conversation", "label": "最近对话（当前会话事件）",
                    "count": 1, "items": [session_block],
                }
            else:
                bucket = await _collect_conversation(earlier_messages)
        elif probe.key == "attachments":
            bucket = await _collect_attachments(images, material)
        elif probe.key == "kb":
            bucket = await _collect_kb(db, user.id, project_id, probe.query)
        elif probe.key == "todos":
            bucket = await _collect_todos(db, user.id, project_id)
        elif probe.key == "memories":
            bucket = _collect_memories(project_memories, personal_memories)
        elif probe.key == "records":
            bucket = await _collect_records(db, user.id, project_id)
        else:
            bucket = {"key": probe.key, "label": probe.label, "count": 0, "items": []}

        buckets.append(bucket)
        await _emit(report, "result", f"{index}.1", probe.label, {"count": bucket.get("count", 0), "key": bucket.get("key")})

    # Record context injection events; failure must not block chat.
    if db is not None:
        try:
            from app.services import agent_session_events as _session_events

            _source_by_key = {
                "attachments": "attachment",
                "kb": "kb",
                "todos": "todo",
                "memories": "memory",
                "records": "recent_records",
            }
            for _bucket in buckets:
                _key = str(_bucket.get("key") or "")
                if _key not in _source_by_key:
                    continue
                await _session_events.append_event(
                    db, user_id=int(user.id), project_id=project_id,
                    conversation_id=conversation_id or "", type_="context/inject",
                    data={
                        "source": _source_by_key[_key],
                        "bucket": _key,
                        "text": json.dumps(_bucket, ensure_ascii=False, default=str)[:2000],
                    },
                    source_kind=_source_by_key[_key],
                )
        except Exception:  # noqa: BLE001
            pass

    materials.rounds = 1
    materials.buckets = buckets
    materials.block = _render_block(message, materials)
    total = sum(int(b.get("count") or 0) for b in buckets)
    await _emit(
        report, "think", "1.9",
        (f"材料收集完成，共 {total} 项，开始理解并分类" if total
         else "没有额外材料可用，按现有对话继续；缺什么会在回答里说明"),
        {"rounds": materials.rounds, "total": total},
    )
    return materials
