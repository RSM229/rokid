"""派单工具（从 agent_tools 拆出）。"""
from __future__ import annotations

from datetime import datetime

from app.models.task_assignment import TaskAssignment, TaskCategory, TaskPriority
from app.models.user import User as _User
from app.services.agent_tool_base import ToolContext, need_more as _need_more, ok as _ok
from app.services.audit_log import audit
from app.services.permissions import project_members_with_permission
from app.services.task_service import create_task


async def _dispatch_task(ctx: ToolContext, args: dict) -> dict:
    title = str(args.get("title") or "").strip()
    if not title:
        return _need_more(["任务标题"], "请说一下任务标题，例如「检查 3 号楼二层临边防护」。")

    assignee_id: int | None = None
    assignee_name = str(args.get("assignee_name") or args.get("assignee") or "").strip()
    raw_id = str(args.get("assignee_id") or "").strip()
    if raw_id.isdigit():
        assignee_id = int(raw_id)
    elif assignee_name:
        rows = await project_members_with_permission(ctx.db, ctx.project_id, "task_receive")
        for member, user_row in rows:
            names = {user_row.real_name or "", user_row.username or ""}
            if assignee_name in names or assignee_name in (user_row.real_name or ""):
                assignee_id = user_row.id
                break
        if assignee_id is None:
            candidates = "、".join(
                f"{u.real_name}" for _m, u in rows[:8]
            ) or "（本项目暂无可派人成员）"
            return _need_more(
                ["被指派人"],
                f"我在本项目没找到叫「{assignee_name}」的可派人员。本项目可指派：{candidates}。请确认姓名后再说一次。",
            )
    if assignee_id is None:
        rows = await project_members_with_permission(ctx.db, ctx.project_id, "task_receive")
        candidates = "、".join(f"{u.real_name}" for _m, u in rows[:8]) or "（本项目暂无可派人成员）"
        return _need_more(
            ["被指派人"],
            f"要指派给谁？本项目可指派：{candidates}。请说姓名。",
        )

    category = str(args.get("category") or "").strip()
    valid_cats = [c.value for c in TaskCategory]
    if category not in valid_cats:
        category = "其他事务" if "其他事务" in valid_cats else valid_cats[0]
    priority = str(args.get("priority") or "").strip()
    valid_pris = [p.value for p in TaskPriority]
    if priority not in valid_pris:
        priority = "中" if "中" in valid_pris else valid_pris[0]

    result = await create_task(
        ctx.db,
        project_id=ctx.project_id,
        user=ctx.user,
        title=title[:200],
        assignee_id=assignee_id,
        description=str(args.get("description") or "").strip()[:2000] or None,
        category=category,
        priority=priority,
        notify_glasses=True,
    )

    assignee = await ctx.db.get(_User, assignee_id)
    assignee_label = (assignee.real_name if assignee else None) or f"用户#{assignee_id}"
    await audit(ctx.db, ctx.user, "agent_write", {
        "tool": "dispatch_task", "entity": "task_assignment", "id": result.get("task_id"),
    })
    # 已知缺口：create_task 已在自己的 UoW 提交；audit 这里是第二段事务。
    # 后续应把 audit 回调传给 create_task，合并成一个 UoW。
    await ctx.db.commit()

    task = await ctx.db.get(TaskAssignment, result.get("task_id"))
    return _ok(
        f"已派单给 {assignee_label}：{title}（任务 #{result.get('task_id')}，{category}，优先级「{priority}」）。对方会收到眼镜端与微信通知。",
        card={
            "kind": "task", "id": result.get("task_id"), "title": title[:60],
            "sub": f"已派给 {assignee_label}", "status": task.status if task else "待接单",
            "time": str(datetime.now().date()),
        },
        actions=[{"type": "navigate", "label": "查看我的派单", "url": "/pages/todo/index"}],
        undo=None,
        data={"task_id": result.get("task_id"), "assignee_id": assignee_id},
    )
