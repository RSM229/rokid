"""整理计划列表/详情路由（从 agent.py 拆出）。"""
from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.agent_draft import AgentReviewPlan
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import agent_review_plan, agent_runtime

router = APIRouter()


def _permission_issues(plan: dict, user: User | None) -> list[str]:

    if user is None:
        return []
    from app.services.agent_review_execute import RECORD_PERMISSIONS

    issues: list[str] = []
    for index, event in enumerate(plan.get("events") or [], 1):
        record_type = str((event or {}).get("record_type") or "").strip()
        permission = RECORD_PERMISSIONS.get(record_type)
        if permission and not user.has_permission(permission):
            issues.append(
                f"事项 {index} 的“{record_type}”需要 {permission} 权限，当前角色没有该权限；"
                "可改为巡视等有权限的类型，或联系管理员开通"
            )
    return issues


def _review_plan_payload(row: AgentReviewPlan, user: User | None = None) -> dict[str, Any]:
    try:
        plan = json.loads(row.plan_json or "{}")
    except (TypeError, ValueError):
        plan = {}
    try:
        execution_result = json.loads(row.execution_result_json or "null")
    except (TypeError, ValueError):
        execution_result = None
    request_plan = plan.get("request_plan") if isinstance(plan.get("request_plan"), dict) else {}
    request_id = agent_runtime.normalize_request_id(
        plan.get("request_id") or request_plan.get("request_id")
        or f"legacy-review-plan-{row.id}",
    )
    from app.services.agent_form_requirements import enrich_plan

    view_plan = enrich_plan(plan)
    return {
        "id": row.id, "conversation_id": row.conversation_id,
        "request_id": request_id,
        "execution_id": agent_runtime.review_execution_id(
            row.id, row.confirmed_revision or row.revision,
        ),
        "revision": row.revision, "status": row.status,
        "confirmed_revision": row.confirmed_revision,
        "executed_revision": row.executed_revision,
        "execution_result": execution_result,
        "plan": view_plan,
        "issues": agent_review_plan.review_issues(plan) + _permission_issues(plan, user),
        "updated_at": row.updated_at.isoformat(),
    }


@router.get("/review-plans")
async def list_review_plans(
    conversation_id: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(AgentReviewPlan).where(
        AgentReviewPlan.user_id == user.id,
        AgentReviewPlan.project_id == getattr(user, "project_id", None),
    )
    if conversation_id and conversation_id.strip():
        stmt = stmt.where(AgentReviewPlan.conversation_id == conversation_id.strip()[:64])
    rows = (await db.execute(stmt.order_by(AgentReviewPlan.updated_at.desc()))).scalars().all()
    return {"plans": [_review_plan_payload(row, user) for row in rows]}


@router.get("/review-plans/{plan_id}")
async def get_review_plan(
    plan_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = (await db.execute(select(AgentReviewPlan).where(
        AgentReviewPlan.id == plan_id, AgentReviewPlan.user_id == user.id,
    ))).scalars().first()
    if not row:
        raise HTTPException(404, "整理计划不存在")
    if row.project_id != getattr(user, "project_id", None):
        raise HTTPException(403, "整理计划不属于当前项目")
    return _review_plan_payload(row, user)
