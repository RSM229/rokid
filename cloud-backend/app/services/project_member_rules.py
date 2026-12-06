"""项目成员岗位规则（从 routers/project.py 下沉）。"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project_member import ProjectMember
from app.models.user import ROLE_EXCLUSIVE, ROLE_LABELS, UserRole


def validate_member_roles(
    role: str | None, extra_roles: list[str] | None
) -> tuple[str | None, list[str]]:
    """校验岗位合法性 + 排他岗位约束。返回 (主岗, 附加岗)。"""
    valid = {m.value for m in UserRole}
    if role is not None and role not in valid:
        raise HTTPException(status_code=400, detail="项目岗位无效")

    extras: list[str] = []
    for item in extra_roles or []:
        if item not in valid:
            raise HTTPException(status_code=400, detail=f"附加岗位无效: {item}")
        if item in ROLE_EXCLUSIVE:
            raise HTTPException(
                status_code=400,
                detail=f"「{ROLE_LABELS.get(item, item)}」为排他岗位，不能作为附加岗位",
            )
        if item == role:
            continue
        if item not in extras:
            extras.append(item)
    return role, extras


async def assert_exclusive_ok(
    db: AsyncSession, project_id: int, role: str | None, exclude_user_id: int | None = None
) -> None:
    """排他岗位基数校验：同一项目内「总监 / 总监代表」各最多 1 名。"""
    if role not in ROLE_EXCLUSIVE:
        return
    query = select(ProjectMember.user_id).where(
        ProjectMember.project_id == project_id,
        ProjectMember.role == role,
        ProjectMember.left_at.is_(None),
    )
    if exclude_user_id is not None:
        query = query.where(ProjectMember.user_id != exclude_user_id)
    row = (await db.execute(query)).first()
    if row is not None:
        raise HTTPException(
            status_code=409,
            detail=f"该项目已有「{ROLE_LABELS.get(role, role)}」，排他岗位每项目仅 1 名",
        )
