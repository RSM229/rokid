"""派单领域服务。

从 routers/task.py 抽出，避免 services 反向依赖 routers。
路由层保留请求模型/权限依赖；Agent 工具直接调用本服务。
"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task_assignment import (
    TaskAssignment,
    TaskCategory,
    TaskPriority,
    TaskStatus,
)
from app.models.user import User
from app.services.audit_log import audit
from app.services.permissions import member_role_codes, permissions_for_roles


async def create_task(
    db: AsyncSession,
    *,
    project_id: int,
    user: User,
    title: str,
    assignee_id: int,
    description: str | None = None,
    priority: str = "中",
    category: str = "其他事务",
    deadline: datetime | None = None,
    location: str | None = None,
    section: str | None = None,
    attachments: list[str] | None = None,
    notify_glasses: bool = True,
    audit_entity: str | None = None,
    audit_tool: str = "dispatch_task",
) -> dict:
    """派单：总监/总代 → 工程师/监理员。

    事务边界在本用例：校验/写入在一个 UoW 内完成；
    通知/待办 hook 只在 commit 成功后执行。
    """
    from app.services.unit_of_work import UnitOfWork

    async with UnitOfWork(db) as uow:
        if project_id is None:
            raise HTTPException(400, "请先选择或绑定项目")
        result = await db.execute(select(User).where(User.id == assignee_id))
        assignee = result.scalar_one_or_none()
        if not assignee:
            raise HTTPException(404, "被指派用户不存在")

        assignee_roles = await member_role_codes(db, assignee.id, project_id)
        if not assignee_roles:
            raise HTTPException(400, "被指派用户不属于当前项目")
        if "task_receive" not in permissions_for_roles(assignee_roles):
            raise HTTPException(400, "被指派用户在该项目的岗位无法接收任务")

        valid_categories = {c.value for c in TaskCategory}
        if category not in valid_categories:
            raise HTTPException(400, f"派单类别非法：{category}")

        valid_priorities = {p.value for p in TaskPriority}
        if priority not in valid_priorities:
            raise HTTPException(400, f"优先级非法：{priority}")

        task = TaskAssignment(
            title=title,
            description=description,
            status=TaskStatus.PENDING.value,
            priority=priority,
            category=category,
            assigner_id=user.id,
            assignee_id=assignee_id,
            project_id=project_id,
            deadline=deadline,
            location=location,
            section=section,
            attachments=json.dumps(attachments, ensure_ascii=False) if attachments else None,
            notify_glasses=notify_glasses,
        )
        db.add(task)
        await uow.flush()
        await db.refresh(task)
        if audit_entity:
            await audit(db, user, "agent_write", {
                "tool": audit_tool, "entity": audit_entity, "id": task.id,
            })

        if notify_glasses:
            async def _notify_after_commit() -> None:
                try:
                    from app.services.notification import push_realtime, push_to_glasses, push_to_wechat

                    await push_to_glasses(
                        user_id=assignee_id,
                        title=f"新派单：{title}",
                        body=f"发起人：{user.real_name}，请尽快接单",
                        payload={"task_id": task.id, "type": "task_assign"},
                    )
                    await push_realtime(
                        user_id=assignee_id,
                        event_type="task_assigned",
                        data={
                            "task_id": task.id,
                            "title": title,
                            "assigner": user.real_name,
                            "priority": priority,
                            "category": category,
                        },
                    )
                    await push_to_wechat(
                        db,
                        user_id=assignee_id,
                        template_key="task_assigned",
                        data={
                            "thing1": {"value": title[:20]},
                            "thing2": {"value": user.real_name},
                            "phrase3": {"value": priority},
                        },
                        page=f"pages/todo/index?id={task.id}",
                    )
                except Exception:
                    pass

            uow.after_commit(_notify_after_commit)

        from app.services.szjt_todo_hook import notify_todo_assigned
        uow.after_commit(lambda: notify_todo_assigned(task, assignee))
        await uow.commit()

    return {"detail": "派单成功", "task_id": task.id}
