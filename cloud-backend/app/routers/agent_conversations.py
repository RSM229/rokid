"""会话列表/详情/删除路由（从 agent.py 拆出）。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import agent_scope, agent_tools

router = APIRouter()


@router.get("/conversations")
async def agent_conversations(
    limit: int = 30,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    scope = await agent_scope.resolve_agent_scope(db, user)
    conversations = await agent_tools.list_conversation_summaries(
        db, user.id, limit, project_id=scope.project_id,
    )
    return {"conversations": conversations, "project_id": scope.project_id}


@router.get("/conversations/{conversation_id}")
async def agent_conversation_detail(
    conversation_id: str,
    limit: int = 30,
    before_id: int | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scope = await agent_scope.resolve_agent_scope(db, user)
    detail = await agent_tools.get_conversation_detail(
        db, user.id, conversation_id.strip()[:64], project_id=scope.project_id,
        limit=limit, before_id=before_id,
    )
    if not detail:
        raise HTTPException(status_code=404, detail="会话不存在")
    return detail


@router.delete("/conversations/{conversation_id}")
async def agent_conversation_delete(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scope = await agent_scope.resolve_agent_scope(db, user)
    deleted = await agent_tools.delete_conversation(
        db, user.id, conversation_id.strip()[:64], project_id=scope.project_id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


