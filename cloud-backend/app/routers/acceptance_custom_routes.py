"""自定义验收条目（现场口述收录）审核路由 —— web 后台第二阶段接口。

权限口径与项目规约（agent_memory_routes）一致：
- 审核（approve/reject/edit/offline）：项目总监/总监代表/公司管理员/super_admin；
- 列表：同上（管理视角）；口述来源用户自己也能看到自己提交的草稿状态。
- 项目隔离：项目级条目只在本项目管理页可见；全局（NULL）条目只有
  组织级管理员能审。

注意：审核通过 → active 后检索池缓存 60s 内生效；正式沉淀仍走
「导出合回 xlsx 真源 → 重新生成 acceptance_checklists.py」的回收流程。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.acceptance_custom import AcceptanceCustomItem
from app.models.user import Project, User
from app.routers.auth import get_current_user
from app.services import acceptance_custom_store
from app.services.agent_scope import resolve_project_memory_scope

router = APIRouter()


class CustomItemReviewRequest(BaseModel):
    approve: bool = True


class CustomItemUpdateRequest(BaseModel):
    key_process: Optional[str] = Field(default=None, max_length=200)
    kind: Optional[str] = Field(default=None, max_length=16)
    acceptance_type: Optional[str] = Field(default=None, max_length=64)
    points: Optional[list[str]] = None
    unit: Optional[str] = Field(default=None, max_length=120)
    division: Optional[str] = Field(default=None, max_length=120)
    active: Optional[bool] = None


async def _manager_scope(db: AsyncSession, user: User) -> Any:
    scope = await resolve_project_memory_scope(db, user)
    if not (scope.is_org_admin or scope.can_manage_project_memory):
        raise HTTPException(status_code=403, detail="只有总监/总监代表/公司管理员可以审核自定义验收条目")
    return scope


def _payload(row: AcceptanceCustomItem, author_name: str = "") -> dict[str, Any]:
    try:
        points = json.loads(row.points_json or "[]")
    except Exception:
        points = []
    return {
        "id": row.id,
        "project_id": row.project_id,
        "key_process": row.key_process,
        "kind": row.kind,
        "acceptance_type": row.acceptance_type,
        "points": points,
        "unit": row.unit,
        "division": row.division,
        "source": row.source,
        "status": row.status,
        "active": bool(row.active),
        "created_by": row.created_by,
        "created_by_name": author_name,
        "reviewed_by": row.reviewed_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.get("/custom-items")
async def list_custom_items(
    status: str = Query(default="draft", pattern="^(draft|active|rejected|all)$"),
    project_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """草稿/生效条目列表（管理视角 + 口述人自查）。"""
    scope = await _manager_scope(db, user)
    from sqlalchemy import or_

    conds = []
    if status != "all":
        conds.append(AcceptanceCustomItem.status == status)
    if scope.is_org_admin and not scope.is_super_admin and scope.project_id is not None:
        conds.append(or_(AcceptanceCustomItem.project_id == scope.project_id,
                         AcceptanceCustomItem.project_id.is_(None)))
    elif scope.project_id is not None:
        conds.append(AcceptanceCustomItem.project_id == scope.project_id)
    q = select(AcceptanceCustomItem)
    if conds:
        q = q.where(*conds)
    q = q.order_by(AcceptanceCustomItem.id.desc()).limit(200)
    rows = (await db.execute(q)).scalars().all()

    author_ids = {r.created_by for r in rows if r.created_by}
    names: dict[int, str] = {}
    if author_ids:
        from app.models.user import User as _U

        for u in (await db.execute(select(_U).where(_U.id.in_(author_ids)))).scalars():
            names[int(u.id)] = str(getattr(u, "real_name", "") or getattr(u, "username", "") or "")
    return {"items": [_payload(r, names.get(r.created_by, "")) for r in rows]}


@router.post("/custom-items/{item_id}/review")
async def review_custom_item(
    item_id: int,
    req: CustomItemReviewRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """审核草稿：approve=True → active（进检索池）；False → rejected。"""
    await _manager_scope(db, user)
    row = (await db.execute(
        select(AcceptanceCustomItem).where(AcceptanceCustomItem.id == item_id)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="条目不存在")
    if row.status != "draft":
        raise HTTPException(status_code=409, detail=f"条目当前状态为 {row.status}，只有草稿可审核")
    ok = await acceptance_custom_store.review(
        db, item_id=item_id, approve=req.approve, reviewed_by=user.id,
    )
    if not ok:
        raise HTTPException(status_code=500, detail="审核失败，请稍后重试")
    await db.commit()
    await db.refresh(row)
    return {"item": _payload(row), "message": (
        "已通过，检索池将在 1 分钟内生效" if req.approve else "已驳回")}


@router.patch("/custom-items/{item_id}")
async def update_custom_item(
    item_id: int,
    req: CustomItemUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """审核前修正口述草稿（错别字/要点拆行）；active 条目只允许下线。"""
    await _manager_scope(db, user)
    row = (await db.execute(
        select(AcceptanceCustomItem).where(AcceptanceCustomItem.id == item_id)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="条目不存在")
    if row.status == "active" and any(
            v is not None for v in (req.key_process, req.kind, req.acceptance_type,
                                    req.points, req.unit, req.division)):
        raise HTTPException(status_code=409, detail="生效条目只允许下线（active=false），修改请先驳回")
    changes: dict[str, Any] = {}
    if req.key_process is not None:
        changes["key_process"] = req.key_process.strip()[:200]
    if req.kind is not None:
        changes["kind"] = req.kind.strip()[:16]
    if req.acceptance_type is not None:
        changes["acceptance_type"] = req.acceptance_type.strip()[:64]
    if req.unit is not None:
        changes["unit"] = req.unit.strip()[:120]
    if req.division is not None:
        changes["division"] = req.division.strip()[:120]
    if req.points is not None:
        pts = [str(p).strip() for p in req.points if str(p).strip()]
        if not pts:
            raise HTTPException(status_code=422, detail="要点不能为空")
        changes["points_json"] = json.dumps(pts, ensure_ascii=False)
    if req.active is not None:
        changes["active"] = req.active
    if not changes:
        raise HTTPException(status_code=422, detail="没有可更新的字段")
    changes["updated_at"] = datetime.now()
    for k, v in changes.items():
        setattr(row, k, v)
    if "points_json" in changes or "key_process" in changes:
        acceptance_custom_store._invalidate_cache()
    await db.commit()
    await db.refresh(row)
    return {"item": _payload(row)}
