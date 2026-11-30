# -*- coding: utf-8 -*-
"""回归：用户自助申请加入项目 + 管理员待办审批（2026-11-30）。

- 申请只写申请单，绝不写 project_members；
- 管理员批准后按申请里的自选岗位入项目，并同步用户上下文；
- 重复待审申请被拒绝；驳回写理由且不产生成员关系；
- 公司级管理员可查看全部项目与全部人员（不隔离）。

跑法：cd cloud-backend && python -m unittest tests.test_project_join_requests -v
"""
from __future__ import annotations

import importlib
import os
import pkgutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

import app.models  # noqa: E402

for _mod in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module("app.models." + _mod.name)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.db import Base  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.project_join_request import ProjectJoinRequest  # noqa: E402
from app.models.project_member import ProjectMember  # noqa: E402
from app.models.user import User  # noqa: E402
from app.routers.auth import (  # noqa: E402
    _can_list_all_projects,
    approve_join_request,
    create_join_request,
    list_join_requests,
    list_users,
    reject_join_request,
    require_user_directory_access,
)
from app.routers.auth import (  # noqa: E402
    CreateJoinRequestRequest,
    RejectJoinRequestRequest,
)


class ProjectJoinRequestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory() as db:
            admin = User(
                username="admin", real_name="管理员", password_hash="x",
                role="", org_role="admin", is_active=True,
            )
            applicant = User(
                username="zhang", real_name="张三", password_hash="x",
                role="", is_active=True,
            )
            project = Project(name="示范工程", code="JOIN-1", status="active")
            db.add_all([admin, applicant, project])
            await db.commit()
            self.admin_id, self.user_id, self.project_id = admin.id, applicant.id, project.id

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_apply_then_admin_approve_grants_requested_role(self):
        async with self.factory() as db:
            applicant = await db.get(User, self.user_id)
            admin = await db.get(User, self.admin_id)
            created = await create_join_request(
                CreateJoinRequestRequest(
                    project_id=self.project_id, role="inspector", message="申请参与现场监理"
                ),
                applicant, db,
            )
            member = (await db.execute(
                select(ProjectMember).where(ProjectMember.user_id == self.user_id)
            )).scalar_one_or_none()
            self.assertIsNone(member, "申请阶段不得产生项目成员权限")

            result = await approve_join_request(created["id"], admin, db)
            self.assertEqual(result["role"], "inspector")
            member = (await db.execute(
                select(ProjectMember).where(ProjectMember.user_id == self.user_id)
            )).scalar_one()
            self.assertEqual(member.project_id, self.project_id)
            self.assertEqual(member.role, "inspector")
            self.assertEqual(applicant.project_id, self.project_id)

            pending = await list_join_requests("approved", 1, 50, admin, db)
            self.assertEqual(pending["total"], 1)
            self.assertEqual(pending["items"][0]["project_name"], "示范工程")

    async def test_duplicate_pending_and_reject(self):
        async with self.factory() as db:
            applicant = await db.get(User, self.user_id)
            admin = await db.get(User, self.admin_id)
            created = await create_join_request(
                CreateJoinRequestRequest(project_id=self.project_id, role="witness"),
                applicant, db,
            )
            with self.assertRaises(HTTPException) as ctx:
                await create_join_request(
                    CreateJoinRequestRequest(project_id=self.project_id, role="inspector"),
                    applicant, db,
                )
            self.assertEqual(ctx.exception.status_code, 409)

            await reject_join_request(
                created["id"], RejectJoinRequestRequest(reason="人员已满"), admin, db
            )
            row = await db.get(ProjectJoinRequest, created["id"])
            self.assertEqual(row.status, "rejected")
            self.assertEqual(row.reject_reason, "人员已满")
            self.assertEqual(
                (await db.execute(select(ProjectMember).where(
                    ProjectMember.user_id == self.user_id
                ))).scalar_one_or_none(),
                None,
            )

    async def test_admin_has_global_user_and_project_visibility(self):
        async with self.factory() as db:
            admin = await db.get(User, self.admin_id)
            self.assertTrue(_can_list_all_projects(admin))
            checker = require_user_directory_access()
            self.assertEqual(await checker(user=admin), admin)
            result = await list_users(user=admin, db=db)
            ids = [item["id"] for item in result["items"]]
            self.assertIn(self.admin_id, ids)
            self.assertIn(self.user_id, ids)


if __name__ == "__main__":
    unittest.main()
