"""安全审计写入（从 agent_tools 下沉）。

只负责 add/flush，不 commit；调用方用 UoW 决定事务边界。
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.security_audit import SecurityAudit
from app.models.user import User


async def audit(db: AsyncSession, user: User, action: str, detail: dict[str, Any]) -> None:
    db.add(SecurityAudit(
        user_id=user.id,
        username=user.username,
        action=action,
        detail=json.dumps(detail, ensure_ascii=False),
    ))
    await db.flush()
