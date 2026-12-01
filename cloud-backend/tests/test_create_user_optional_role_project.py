# -*- coding: utf-8 -*-
"""回归：建号不强制主岗 / 所属项目（2026-11-30）。

公司成员先入册，岗位与项目归属后续在「项目成员管理」指派：
- `POST /auth/users` 省略 role / project_id 不应 422；
- 不写 project_members，`users.role` 用空串表示「暂无主岗」；
- `PUT /auth/users/{id}` 显式 role="" / project_id=None 可清空。

跑法：cd cloud-backend && python -m unittest tests.test_create_user_optional_role_project -v
"""
from __future__ import annotations

import importlib
import os
import pkgutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

import app.models  # noqa: E402

for _mod in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module("app.models." + _mod.name)

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.db import Base  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.project_member import ProjectMember  # noqa: E402
from app.models.user import User  # noqa: E402
from app.routers.auth import (  # noqa: E402
    ApproveRegistrationRequest, CreateUserRequest, UpdateUserRequest,
)
from app.routers.auth import (  # noqa: E402
    approve_registration, batch_import_users, create_user, delete_user, update_user,
)
from app.models.user import AUDIT_PENDING  # noqa: E402


class _FakeUploadFile:
    filename = "import.xlsx"

    async def read(self) -> bytes:
        return b"stub"


class CreateUserOptionalFieldsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory() as db:
            project = Project(name="测试项目", code="T1")
            db.add(project)
            await db.flush()
            self.project_id = project.id
            manager = User(
                username="boss", real_name="超管", password_hash="x",
                role="", org_role="super_admin", is_active=True,
            )
            db.add(manager)
            await db.commit()
            self.manager_id = manager.id

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_create_without_role_or_project(self):
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            result = await create_user(
                CreateUserRequest(username="plain", password="Passw0rd!", real_name="普通成员"),
                manager, db,
            )
            created = await db.get(User, result["user_id"])
            self.assertEqual(created.role, "")
            self.assertIsNone(created.project_id)
            count = (await db.execute(
                select(func.count(ProjectMember.id)).where(ProjectMember.user_id == created.id)
            )).scalar_one()
            self.assertEqual(count, 0, "无项目时不应写入项目成员行")

    async def test_create_with_two_char_chinese_name_as_username(self):
        """用户名=真实姓名：2 字中文姓名也可建号（前端已合为一个字段）。"""
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            result = await create_user(
                CreateUserRequest(username="李四", password="Passw0rd!", real_name="李四"),
                manager, db,
            )
            created = await db.get(User, result["user_id"])
            self.assertEqual(created.username, "李四")
            self.assertEqual(created.real_name, "李四")
            self.assertEqual(created.role, "")
            self.assertIsNone(created.project_id)

    async def test_create_with_project_but_no_role(self):
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            result = await create_user(
                CreateUserRequest(
                    username="inproject", password="Passw0rd!", real_name="待定岗",
                    project_id=self.project_id,
                ),
                manager, db,
            )
            member = (await db.execute(
                select(ProjectMember).where(ProjectMember.user_id == result["user_id"])
            )).scalar_one()
            self.assertEqual(member.project_id, self.project_id)
            self.assertIsNone(member.role)

    async def test_update_can_clear_role_and_project(self):
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            created = await create_user(
                CreateUserRequest(
                    username="clearme", password="Passw0rd!", real_name="测试",
                    role="inspector", project_id=self.project_id,
                ),
                manager, db,
            )
            await update_user(
                created["user_id"],
                UpdateUserRequest(role="", project_id=None),
                manager, db,
            )
            target = await db.get(User, created["user_id"])
            self.assertEqual(target.role, "")
            self.assertIsNone(target.project_id)

    async def test_delete_user_without_role_or_project(self):
        """只建号的账号（无主岗/无项目）仍可正常删除。"""
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            created = await create_user(
                CreateUserRequest(username="deleteme", password="Passw0rd!", real_name="待删"),
                manager, db,
            )
            result = await delete_user(created["user_id"], manager, db)
            self.assertIn("已删除", result["detail"])
            self.assertIsNone(await db.get(User, created["user_id"]))

    async def test_batch_import_without_role_or_project(self):
        rows = [{
            "line": 2, "real_name": "批量成员", "username": "batchmember",
            "phone": "", "role": "", "org_role": "", "project": "", "password": "",
        }]
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            with patch.object(
                sys.modules["app.routers.auth"], "_parse_import_rows", return_value=rows
            ):
                report = await batch_import_users(
                    file=_FakeUploadFile(),
                    default_password="Passw0rd!",
                    dry_run=False,
                    manager=manager,
                    db=db,
                )
            self.assertEqual(report["created"], 1, report["rows"])
            created = (await db.execute(
                select(User).where(User.username == "batchmember")
            )).scalar_one()
            self.assertEqual(created.role, "")
            self.assertIsNone(created.project_id)
            count = (await db.execute(
                select(func.count(ProjectMember.id)).where(ProjectMember.user_id == created.id)
            )).scalar_one()
            self.assertEqual(count, 0)

    async def test_approve_without_role_or_project(self):
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            applicant = User(
                username="applicant", real_name="申请人", password_hash="x",
                role="inspector", audit_status=AUDIT_PENDING,
            )
            db.add(applicant)
            await db.commit()
            result = await approve_registration(
                applicant.id,
                ApproveRegistrationRequest(project_id=None, roles=[]),
                manager, db,
            )
            approved = await db.get(User, applicant.id)
            self.assertEqual(approved.audit_status, "approved")
            self.assertEqual(approved.role, "", result)
            self.assertIsNone(approved.project_id)
            count = (await db.execute(
                select(func.count(ProjectMember.id)).where(ProjectMember.user_id == applicant.id)
            )).scalar_one()
            self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
