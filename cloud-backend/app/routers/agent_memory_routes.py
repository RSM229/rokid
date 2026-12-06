"""个人记忆/项目记忆路由（从 agent.py 拆出）。"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.user import Project, User
from app.routers.auth import get_current_user
from app.services import agent_preferences, agent_project_memories, agent_scope

router = APIRouter()


class PreferenceCreateRequest(BaseModel):
    rule: str = Field(min_length=1, max_length=500)
    category: str = "general"
    source: str = "user_declared"

    project_id: Optional[int] = None


class PreferenceToggleRequest(BaseModel):
    active: bool


class PreferenceUpdateRequest(BaseModel):
    rule: str = Field(min_length=1, max_length=500)
    category: str = "general"


class PreferenceScopeRequest(BaseModel):

    scope: str = "global"


class ProjectMemoryCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=500)
    category: str = "general"
    kind: str = "rule"


class ProjectMemoryUpdateRequest(BaseModel):
    content: Optional[str] = Field(default=None, max_length=500)
    category: Optional[str] = None
    kind: Optional[str] = None
    active: Optional[bool] = None
    pinned: Optional[bool] = None


class ProjectMemoryApproveRequest(BaseModel):
    approve: bool = True


def _preference_payload(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "rule": row.rule,
        "category": row.category,
        "source": row.source,
        "active": row.active,
        "project_id": getattr(row, "project_id", None),
        "created_at": row.created_at.isoformat() if getattr(row, "created_at", None) else None,
        "updated_at": row.updated_at.isoformat() if getattr(row, "updated_at", None) else None,
    }


async def _project_memory_payloads(db: AsyncSession, rows: list[Any]) -> list[dict[str, Any]]:

    author_ids = {
        int(row.author_id) for row in rows
        if getattr(row, "author_id", None) is not None
    }
    names: dict[int, str] = {}
    if author_ids:
        users = (await db.execute(
            select(User).where(User.id.in_(author_ids))
        )).scalars().all()
        names = {int(item.id): (item.real_name or item.username or "") for item in users}
    return [
        {
            "id": row.id,
            "content": row.content,
            "kind": row.kind,
            "category": row.category,
            "source": row.source,
            "status": row.status,
            "active": row.active,
            "pinned": row.pinned,
            "author_id": row.author_id,
            "author_name": names.get(int(row.author_id or 0), ""),
            "approved_by": row.approved_by,
            "use_count": int(getattr(row, "use_count", 0) or 0),
            "last_used_at": (
                row.last_used_at.isoformat() if getattr(row, "last_used_at", None) else None
            ),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        for row in rows
    ]


async def _project_memory_scope(db: AsyncSession, user: User):

    try:
        return await agent_scope.resolve_project_memory_scope(db, user)
    except agent_scope.ProjectContextError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _source_for_project_memory(scope) -> str:
    if scope.is_super_admin:
        return "system"
    if "chief_supervisor" in scope.role_codes:
        return "chief_declared"
    if "deputy_chief" in scope.role_codes:
        return "deputy_declared"
    return "member_suggested"


async def _project_memory_payload_one(db: AsyncSession, row: Any) -> dict[str, Any]:
    payloads = await _project_memory_payloads(db, [row])
    return payloads[0] if payloads else {}


@router.get("/preferences")
async def list_preferences(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    category: str | None = None,
):

    scope = await agent_scope.resolve_agent_scope(db, user)
    rows = await agent_preferences.list_all_preferences(
        db, user.id, project_id=scope.project_id,
    )
    payload = [_preference_payload(r) for r in rows]
    if category:
        payload = [p for p in payload if p["category"] == category]
    project = await db.get(Project, scope.project_id) if scope.project_id else None
    return {
        "preferences": payload,
        "project_id": scope.project_id,
        "project_name": str(getattr(project, "name", "") or ""),
        "can_manage_project_memory": scope.can_manage_project_memory,
    }


@router.post("/preferences")
async def create_preference(
    req: PreferenceCreateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    scope = await agent_scope.resolve_agent_scope(db, user)
    binding_project_id: int | None = None
    if req.project_id is not None:
        if scope.project_id is None or int(req.project_id) != int(scope.project_id):
            raise HTTPException(status_code=400, detail="只能把个人记忆绑定到当前项目")
        binding_project_id = scope.project_id
    try:
        row = await agent_preferences.upsert_preference(
            db,
            user.id,
            req.rule,
            category=req.category,
            source=req.source,
            project_id=binding_project_id,
        )
        await db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _preference_payload(row)


@router.post("/preferences/{preference_id}/scope")
async def set_personal_memory_scope(
    preference_id: int,
    req: PreferenceScopeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    if req.scope not in {"global", "project"}:
        raise HTTPException(status_code=422, detail="scope 只支持 global / project")
    scope = await agent_scope.resolve_agent_scope(db, user)
    target_project_id: int | None = None
    if req.scope == "project":
        if scope.project_id is None:
            raise HTTPException(status_code=400, detail="当前没有项目，无法绑定到项目")
        target_project_id = scope.project_id
    try:
        row = await agent_preferences.set_preference_scope(
            db, user.id, preference_id, target_project_id,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="记忆不存在或不属于当前账号")
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _preference_payload(row)


@router.put("/preferences/{preference_id}")
async def edit_preference(
    preference_id: int,
    req: PreferenceUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    try:
        row = await agent_preferences.update_preference(
            db, user.id, preference_id, req.rule, category=req.category
        )
        if row is None:
            raise HTTPException(status_code=404, detail="记忆不存在或不属于当前账号")
        await db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _preference_payload(row)


@router.delete("/preferences/{preference_id}")
async def delete_preference(
    preference_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    deleted = await agent_preferences.delete_preference(db, user.id, preference_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="记忆不存在或不属于当前账号")
    await db.commit()
    return {"ok": True, "id": preference_id}


@router.patch("/preferences/{preference_id}")
@router.post("/preferences/{preference_id}")
async def toggle_preference(
    preference_id: int,
    req: PreferenceToggleRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    updated = await agent_preferences.set_preference_active(
        db, user.id, preference_id, req.active
    )
    if not updated:
        raise HTTPException(status_code=404, detail="偏好不存在或不属于当前用户")
    await db.commit()
    return {"ok": True, "id": preference_id, "active": req.active}







@router.get("/project-memories")
async def list_project_memories(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    scope = await _project_memory_scope(db, user)
    can_manage = scope.can_manage_project_memory
    if can_manage:
        rows = await agent_project_memories.list_management_memories(db, scope.project_id)
        pending = await agent_project_memories.list_pending_memories(db, scope.project_id)
        audit = await agent_project_memories.list_audit(db, scope.project_id)
        usage = await agent_project_memories.usage_summary(db, scope.project_id)
    else:
        rows = await agent_project_memories.list_active_memories(db, scope.project_id)
        pending = []
        audit = []
        usage = []
    project = await db.get(Project, scope.project_id)
    return {
        "project_id": scope.project_id,
        "project_name": str(getattr(project, "name", "") or ""),
        "can_manage": can_manage,
        "maintainers": await agent_project_memories.project_maintainers(db, scope.project_id),
        "memories": await _project_memory_payloads(db, rows),
        "pending": await _project_memory_payloads(db, pending),
        "usage": usage,
        "audit": audit,
    }


@router.post("/project-memories")
async def create_project_memory(
    req: ProjectMemoryCreateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    scope = await _project_memory_scope(db, user)
    can_manage = scope.can_manage_project_memory
    try:
        row = await agent_project_memories.create_memory(
            db,
            scope.project_id,
            req.content,
            actor_id=user.id,
            actor_roles=scope.role_codes,
            category=req.category,
            kind=req.kind,
            status=(
                agent_project_memories.STATUS_ACTIVE if can_manage
                else agent_project_memories.STATUS_PENDING
            ),
            source=_source_for_project_memory(scope),
        )
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "ok": True,
        "pending": row.status == agent_project_memories.STATUS_PENDING,
        "message": (
            "已提交给项目总监确认"
            if row.status == agent_project_memories.STATUS_PENDING
            else "已加入项目规约，全项目下一轮对话生效"
        ),
        "memory": await _project_memory_payload_one(db, row),
    }


@router.put("/project-memories/{memory_id}")
@router.patch("/project-memories/{memory_id}")
@router.post("/project-memories/{memory_id}")
async def update_project_memory(
    memory_id: int,
    req: ProjectMemoryUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    scope = await _project_memory_scope(db, user)
    if not scope.can_manage_project_memory:
        raise HTTPException(status_code=403, detail="只有项目总监/总监代表可以维护项目规约")
    try:
        row = await agent_project_memories.update_memory(
            db, scope.project_id, memory_id,
            content=req.content, category=req.category, kind=req.kind,
            pinned=req.pinned, actor_id=user.id,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="项目规约不存在")
        if req.active is not None:
            row = await agent_project_memories.set_memory_active(
                db, scope.project_id, memory_id, req.active, actor_id=user.id,
            )
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "memory": await _project_memory_payload_one(db, row)}


@router.delete("/project-memories/{memory_id}")
async def delete_project_memory(
    memory_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scope = await _project_memory_scope(db, user)
    if not scope.can_manage_project_memory:
        raise HTTPException(status_code=403, detail="只有项目总监/总监代表可以维护项目规约")
    deleted = await agent_project_memories.delete_memory(
        db, scope.project_id, memory_id, actor_id=user.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="项目规约不存在")
    await db.commit()
    return {"ok": True, "id": memory_id}


@router.post("/project-memories/{memory_id}/approve")
async def approve_project_memory(
    memory_id: int,
    req: ProjectMemoryApproveRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    scope = await _project_memory_scope(db, user)
    if not scope.can_manage_project_memory:
        raise HTTPException(status_code=403, detail="只有项目总监/总监代表可以审批项目规约")
    try:
        row = await agent_project_memories.approve_memory(
            db, scope.project_id, memory_id,
            approve=req.approve, approver_id=user.id,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="项目规约不存在")
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "memory": await _project_memory_payload_one(db, row)}


@router.post("/preferences/{preference_id}/publish-to-project")
async def publish_preference_to_project(
    preference_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    scope = await _project_memory_scope(db, user)
    if not scope.can_manage_project_memory:
        raise HTTPException(status_code=403, detail="只有项目总监/总监代表可以发布项目规约")
    preference = await agent_preferences.get_preference(db, user.id, preference_id)
    if preference is None:
        raise HTTPException(status_code=404, detail="个人记忆不存在或不属于当前账号")
    try:
        row = await agent_project_memories.publish_preference(
            db, scope.project_id, preference,
            actor_id=user.id, actor_roles=scope.role_codes,
        )
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "ok": True,
        "project_id": scope.project_id,
        "memory": await _project_memory_payload_one(db, row),
    }
