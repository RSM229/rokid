"""请求/进度/执行实例路由（从 agent.py 拆出）。"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.agent_draft import AgentFlowInstance
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import agent_run_state, agent_runtime

router = APIRouter()


class AgentProgressEventRequest(BaseModel):
    event_id: str = Field(min_length=1, max_length=80)
    stage: str = Field(min_length=1, max_length=64)
    status: str = "completed"
    title: str = Field(min_length=1, max_length=180)
    detail: dict[str, Any] = Field(default_factory=dict)
    terminal: bool = False


class AgentProgressBatchRequest(BaseModel):
    events: list[AgentProgressEventRequest] = Field(default_factory=list, max_length=50)



@router.get("/requests")
async def list_agent_requests(
    limit: int = 20,
    conversation_id: str | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    rows = await agent_runtime.list_request_traces(
        db, user.id, getattr(user, "project_id", None), limit,
        conversation_id=conversation_id,
    )
    return {"requests": [agent_runtime.trace_payload(row) for row in rows]}


@router.get("/conversations/{conversation_id}/active-run")
async def get_active_run(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await agent_run_state.active_run(
        db, user_id=int(user.id), project_id=getattr(user, "project_id", None),
        conversation_id=conversation_id,
    )
    if row is None:
        return {"active": False, "run": None}
    payload = agent_runtime.trace_payload(row)
    return {
        "active": True,
        "run": {
            "request_id": payload["request_id"],
            "status": payload["status"],
            "current_stage": payload["current_stage"],
            "started_at": payload["started_at"],
            "updated_at": payload["updated_at"],
            "stale": payload["stale"],
            "progress_events": (payload.get("progress_events") or [])[-100:],
            "latest_progress_sequence": payload.get("latest_progress_sequence") or 0,
        },
    }


@router.post("/requests/{request_id}/cancel")
async def cancel_agent_request(
    request_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await agent_run_state.request_cancel(
        db, user_id=int(user.id), project_id=getattr(user, "project_id", None),
        request_id=request_id,
    )
    if row is None:
        raise HTTPException(404, "请求追踪不存在")
    status = "cancelling" if str(row.status or "") == "running" else str(row.status or "")
    return {"request_id": row.request_id, "status": status}


@router.get("/requests/{request_id}")
async def get_agent_request(
    request_id: str,
    after_sequence: int = 0,
    progress_only: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    normalized = agent_runtime.normalize_request_id(request_id)
    row = await agent_runtime.get_request_trace(db, normalized, user.id)
    if not row:
        raise HTTPException(404, "请求追踪不存在")
    if row.project_id is not None and row.project_id != getattr(user, "project_id", None):
        raise HTTPException(403, "请求追踪不属于当前项目")
    payload = agent_runtime.trace_payload(row, after_sequence=max(0, after_sequence))
    if progress_only:
        return {
            "request_id": payload["request_id"],
            "status": payload["status"],
            "current_stage": payload["current_stage"],
            "progress_events": payload["progress_events"],
            "latest_progress_sequence": payload["latest_progress_sequence"],
        }
    return payload


@router.post("/requests/{request_id}/progress")
async def append_agent_progress(
    request_id: str,
    req: AgentProgressEventRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    if req.status not in {"running", "completed", "failed", "waiting", "skipped"}:
        raise HTTPException(422, "进度状态无效")
    try:
        detail_size = len(json.dumps(req.detail, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        raise HTTPException(422, "进度详情格式无效")
    if detail_size > 16_000:
        raise HTTPException(413, "进度详情过长")
    project_id = getattr(user, "project_id", None)
    existing = await agent_runtime.get_request_trace(
        db, agent_runtime.normalize_request_id(request_id), int(user.id),
    )
    if existing and existing.project_id is not None and existing.project_id != project_id:
        raise HTTPException(403, "请求追踪不属于当前项目")
    event = await agent_runtime.append_progress_event(
        request_id=request_id,
        user_id=int(user.id),
        project_id=project_id,
        endpoint="/api/agent/progress",
        event_id=req.event_id,
        stage=req.stage,
        status=req.status,
        title=req.title,
        detail=req.detail,
        terminal=req.terminal,
    )
    return {"event": event}


@router.post("/requests/{request_id}/progress/batch")
async def append_agent_progress_batch(
    request_id: str,
    req: AgentProgressBatchRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not req.events:
        return {"events": []}
    project_id = getattr(user, "project_id", None)
    existing = await agent_runtime.get_request_trace(
        db, agent_runtime.normalize_request_id(request_id), int(user.id),
    )
    if existing and existing.project_id is not None and existing.project_id != project_id:
        raise HTTPException(403, "请求追踪不属于当前项目")
    for item in req.events:
        if item.status not in {"running", "completed", "failed", "waiting", "skipped"}:
            raise HTTPException(422, "进度状态无效")
        try:
            detail_size = len(json.dumps(item.detail, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            raise HTTPException(422, "进度详情格式无效")
        if detail_size > 16_000:
            raise HTTPException(413, "进度详情过长")
    persisted = []
    for item in req.events:
        event = await agent_runtime.append_progress_event(
            request_id=request_id,
            user_id=int(user.id),
            project_id=project_id,
            endpoint="/api/agent/progress",
            event_id=item.event_id,
            stage=item.stage,
            status=item.status,
            title=item.title,
            detail=item.detail,
            terminal=item.terminal,
        )
        if event:
            persisted.append(event)
    return {"events": persisted}


@router.get("/executions/{execution_id}")
async def get_agent_execution(
    execution_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    normalized = agent_runtime.normalize_execution_id(execution_id)
    row = (await db.execute(select(AgentFlowInstance).where(
        AgentFlowInstance.execution_id == normalized,
        AgentFlowInstance.user_id == user.id,
        AgentFlowInstance.project_id == getattr(user, "project_id", None),
    ))).scalars().first()
    if not row:
        raise HTTPException(404, "执行实例不存在")
    return agent_runtime.flow_payload(row)


