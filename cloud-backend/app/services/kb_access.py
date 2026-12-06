"""知识库成员/角色访问控制（从 routers/knowledge_base.py 下沉）。"""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_base import (
    KB_ROLE_LEVEL,
    KnowledgeBase,
    KnowledgeBaseMember,
)
from app.models.user import User


async def get_member(
    db: AsyncSession, kb_id: int, user_id: int,
) -> Optional[KnowledgeBaseMember]:
    result = await db.execute(
        select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.kb_id == kb_id,
            KnowledgeBaseMember.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def require_role(
    db: AsyncSession, kb: KnowledgeBase, user: User, min_role: str,
) -> KnowledgeBaseMember:
    member = await get_member(db, kb.id, user.id)
    if member is None:
        if kb.is_builtin:
            return KnowledgeBaseMember(kb_id=kb.id, user_id=user.id, role="viewer")
        raise HTTPException(status_code=403, detail="您不是该知识库成员")
    if KB_ROLE_LEVEL.get(member.role, 0) < KB_ROLE_LEVEL[min_role]:
        raise HTTPException(status_code=403, detail="当前角色权限不足")
    return member
