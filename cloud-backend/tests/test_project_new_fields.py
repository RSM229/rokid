# -*- coding: utf-8 -*-
"""回归：新建项目新增 工程编码 / 建设单位 / 总监（项目负责人）（2026-11-30）。

- 新增字段随 create/update/list 正确落库与回填姓名；
- 选中的总监自动成为项目 chief_supervisor 主岗成员；换人时旧总监降级；
- 不存在的总监用户被拒绝（400）。

跑法：cd cloud-backend && python -m unittest tests.test_project_new_fields -v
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
from app.models.project_member import ProjectMember  # noqa: E402
from app.models.user import User  # noqa: E402
from app.routers.project import (  # noqa: E402
    CreateProjectRequest, UpdateProjectRequest,
    create_project, list_projects, update_project,
)


class ProjectNewFieldsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory() as db:
            boss = User(
                username="boss", real_name="超管", password_hash="x",
                role="", org_role="super_admin", is_active=True,
            )
            chief = User(
                username="chief1", real_name="总监甲", password_hash="x",
                role="chief_supervisor", is_active=True,
            )
            db.add_all([boss, chief])
            await db.commit()
            self.manager_id, self.chief_id = boss.id, chief.id

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_create_stores_new_fields_and_assigns_chief(self):
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            info = await create_project(
                CreateProjectRequest(
                    name="示范工程", code="NEW-1",
                    engineering_code="GC-2026-001", owner_unit="某某建设单位",
                    chief_supervisor_id=self.chief_id,
                ),
                manager, db,
            )
            project = await db.get(Project, info.id)
            self.assertEqual(project.engineering_code, "GC-2026-001")
            self.assertEqual(project.owner_unit, "某某建设单位")
            self.assertEqual(project.chief_supervisor_id, self.chief_id)

            member = (await db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == project.id,
                    ProjectMember.user_id == self.chief_id,
                )
            )).scalar_one_or_none()
            self.assertIsNotNone(member)
            self.assertEqual(member.role, "chief_supervisor")
            self.assertIsNone(member.left_at)

            infos = await list_projects(include_closed=True, user=manager, db=db)
            row = next(i for i in infos if i.id == project.id)
            self.assertEqual(row.chief_supervisor_name, "总监甲")
            self.assertEqual(row.owner_unit, "某某建设单位")

    async def test_update_chief_demotes_old_and_promotes_new(self):
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            created = await create_project(
                CreateProjectRequest(name="换总监工程", code="NEW-2", chief_supervisor_id=self.chief_id),
                manager, db,
            )
            new_chief = User(
                username="chief2", real_name="总监乙", password_hash="x",
                role="chief_supervisor", is_active=True,
            )
            db.add(new_chief)
            await db.flush()

            info = await update_project(
                created.id,
                UpdateProjectRequest(
                    engineering_code="GC-2026-002", owner_unit="新建设单位",
                    chief_supervisor_id=new_chief.id,
                ),
                manager, db,
            )
            self.assertEqual(info.engineering_code, "GC-2026-002")
            self.assertEqual(info.chief_supervisor_name, "总监乙")

            old = (await db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == created.id,
                    ProjectMember.user_id == self.chief_id,
                )
            )).scalar_one()
            self.assertNotEqual(old.role, "chief_supervisor")
            promoted = (await db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == created.id,
                    ProjectMember.user_id == new_chief.id,
                )
            )).scalar_one()
            self.assertEqual(promoted.role, "chief_supervisor")

    async def test_unknown_chief_is_rejected(self):
        async with self.factory() as db:
            manager = await db.get(User, self.manager_id)
            with self.assertRaises(HTTPException) as ctx:
                await create_project(
                    CreateProjectRequest(name="无效总监", code="NEW-3", chief_supervisor_id=999999),
                    manager, db,
                )
            self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
