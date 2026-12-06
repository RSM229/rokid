"""task.py × szjt_todo_hook 集成测试：业务动作 → 待办推送挂接点。

不真实外呼（mock 挂接层 notify_*），不走 HTTP（Depends 在导入时已求值，
patch 模块属性无效），**直接调用路由函数**——验证挂接点真正落在业务
commit 之后。权限/项目判据由调用方传参自然绕过。
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import Base
from app.main import app  # noqa: F401 —— 触发全部模型注册（TaskAssignment 的 work_record_id 外键需要 work_records 表）
from app.models.task_assignment import TaskAssignment, TaskStatus
from app.models.user import AUDIT_APPROVED, User, UserRole
from app.routers import task as task_router
from app.routers.auth import hash_password
from app.services import szjt_todo_hook as hook


async def _make_user(db, username: str) -> User:
    user = User(
        username=username,
        password_hash=hash_password("x" * 12),
        real_name=username,
        role=UserRole.INSPECTOR.value,
        audit_status=AUDIT_APPROVED,
        project_id=1,  # 满足 require_project_id（派单写入归属判据）
    )
    db.add(user)
    await db.flush()
    return user


class TaskSzjtHookPointTests(unittest.IsolatedAsyncioTestCase):
    """直接调路由函数，验证 notify_* 挂接点在状态流转后触发。"""

    async def asyncSetUp(self):
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}
        )
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        # 待办地址配置为就绪 → 挂接层会走到 notify_*（再 mock 其内部外呼）
        import app.config as config_mod
        self._cfg = patch.object(
            config_mod.settings, "szjt_todo_base_url", "https://todo.example.com"
        )
        self._cfg.start()

    async def asyncTearDown(self):
        self._cfg.stop()
        await self.engine.dispose()

    async def _seed(self, status: str = TaskStatus.PENDING.value) -> tuple:
        async with self.factory() as db:
            chief = await _make_user(db, "chief_szjt")
            inspector = await _make_user(db, "inspector_szjt")
            inspector.szjt_user_code = "UC1461613321869462235"
            inspector.platform_user_id = "1461613321869462235"
            task = TaskAssignment(
                title="X2 旁站",
                status=status,
                priority="中",
                category="其他事务",
                assigner_id=chief.id,
                assignee_id=inspector.id,
            )
            db.add(task)
            await db.commit()
            chief_id, inspector_id, task_id = chief.id, inspector.id, task.id
        # 重新打开 session 拿 ORM 对象（调用路由函数需要）
        db = self.factory()
        chief = await db.get(User, chief_id)
        inspector = await db.get(User, inspector_id)
        task = await db.get(TaskAssignment, task_id)
        return db, chief, inspector, task

    async def test_create_task_fires_assigned(self):
        """派单 → notify_todo_assigned（挂接点生效 + 落库后调用）。"""
        async with self.factory() as db:
            chief = await _make_user(db, "chief_create")
            inspector = await _make_user(db, "inspector_create")
            inspector.szjt_user_code = "UC1461"
            inspector.platform_user_id = "1461"
            await db.commit()
            req = task_router.CreateTaskRequest(
                title="X2 旁站",
                priority="高",
                category="旁站监督",
                assignee_id=inspector.id,
            )
            with patch("app.services.task_service.member_role_codes",
                       return_value=["inspector"]), \
                 patch("app.services.task_service.permissions_for_roles",
                       return_value={"task_receive", "task_assign"}), \
                 patch.object(hook, "notify_todo_assigned") as m_notify:
                resp = await task_router.create_task(req, chief, db)
        self.assertEqual(resp["task_id"] > 0, True)
        m_notify.assert_called_once()
        task_arg, assignee_arg = m_notify.call_args.args
        self.assertEqual(assignee_arg.id, inspector.id)
        self.assertEqual(task_arg.id, resp["task_id"])

    async def test_push_failure_does_not_break_dispatch(self):
        """挂接层内部崩溃（快照段异常）→ 派单仍成功（_guard 保险丝吞掉）。"""
        async with self.factory() as db:
            chief = await _make_user(db, "chief_boom")
            inspector = await _make_user(db, "inspector_boom")
            inspector.szjt_user_code = "UC1"
            await db.commit()
            req = task_router.CreateTaskRequest(
                title="X2 旁站",
                priority="中",
                category="其他事务",
                assignee_id=inspector.id,
            )
            # patch 内部实现（_guard 包着的那个）：快照段抛异常
            # 公共 API notify_todo_assigned 的 _guard 必须吞掉它
            with patch("app.services.task_service.member_role_codes",
                       return_value=["inspector"]), \
                 patch("app.services.task_service.permissions_for_roles",
                       return_value={"task_receive", "task_assign"}), \
                 patch.object(hook, "_notify_todo_assigned",
                              side_effect=RuntimeError("快照段崩溃")):
                resp = await task_router.create_task(req, chief, db)
        self.assertEqual(resp["detail"], "派单成功")

    async def test_respond_reject_fires_rejected(self):
        """拒单 → notify_todo_rejected（result=2 语义）。"""
        db, chief, inspector, task = await self._seed()
        try:
            req = task_router.AcceptTaskRequest(
                action="reject", reject_reason="今日人力不足"
            )
            with patch.object(hook, "notify_todo_rejected") as m_notify:
                resp = await task_router.respond_task(task.id, req, inspector, db)
            self.assertEqual(resp["detail"], "已拒单")
            m_notify.assert_called_once()
            task_arg, user_arg = m_notify.call_args.args
            self.assertEqual(user_arg.id, inspector.id)
            self.assertIn("今日人力不足", m_notify.call_args.kwargs.get("reason", ""))
        finally:
            await db.close()

    async def test_cancel_fires_cancelled(self):
        """取消 → notify_todo_cancelled。"""
        db, chief, inspector, task = await self._seed(TaskStatus.IN_PROGRESS.value)
        try:
            with patch.object(hook, "notify_todo_cancelled") as m_notify:
                resp = await task_router.cancel_task(task.id, chief, db)
            self.assertEqual(resp["detail"], "任务已取消")
            m_notify.assert_called_once()
        finally:
            await db.close()

    async def test_finish_task_fires_completed(self):
        """完成 → notify_todo_completed（complete/complete-with-files 两入口共用）。"""
        db, chief, inspector, task = await self._seed(TaskStatus.IN_PROGRESS.value)
        try:
            with patch.object(hook, "notify_todo_completed") as m_notify, \
                 patch("app.services.notification.push_to_glasses",
                       return_value=None), \
                 patch("app.services.notification.push_realtime",
                       return_value=None):
                resp = await task_router._finish_task(
                    task, inspector, db,
                    completion_remark="已完成旁站", result_files=None,
                )
            self.assertEqual(resp["detail"], "任务已完成")
            m_notify.assert_called_once()
        finally:
            await db.close()

    async def test_reassign_fires_reassigned(self):
        """转派 → notify_todo_reassigned（旧 cancel + 新 create）。"""
        db, chief, inspector, task = await self._seed(TaskStatus.IN_PROGRESS.value)
        try:
            async with self.factory() as db2:
                new_inspector = await _make_user(db2, "new_inspector")
                new_inspector.szjt_user_code = "UC999"
                new_inspector.platform_user_id = "999"
                await db2.commit()
                new_id = new_inspector.id
            new_inspector = await db.get(User, new_id)

            req = task_router.ReassignTaskRequest(
                new_assignee_id=new_inspector.id, reason="现场调度"
            )
            with patch("app.services.permissions.member_role_codes",
                       return_value=["inspector"]), \
                 patch("app.services.permissions.permissions_for_roles",
                       return_value={"task_receive", "task_assign"}), \
                 patch("app.services.task_service.member_role_codes",
                       return_value=["inspector"]), \
                 patch("app.services.task_service.permissions_for_roles",
                       return_value={"task_receive", "task_assign"}), \
                 patch.object(hook, "notify_todo_reassigned") as m_notify:
                resp = await task_router.reassign_task(task.id, req, chief, db)
            self.assertIn("已转派", resp["detail"])
            m_notify.assert_called_once()
            _, old_arg, new_arg = m_notify.call_args.args
            self.assertEqual(old_arg.id, inspector.id)
            self.assertEqual(new_arg.id, new_inspector.id)
        finally:
            await db.close()


if __name__ == "__main__":
    unittest.main()
