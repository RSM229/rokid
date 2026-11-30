"""在当前环境创建 3 个角色测试账号（可在后台删除）。
用户名/密码：t_chief / t_special / t_inspector，密码统一 Test@2026
"""
import asyncio
from sqlalchemy import select, text
import app.models  # noqa: F401  注册全部 mapper
from app.db import async_session
from app.models.user import User, UserRole
from app.models.project_member import ProjectMember
from app.services.passwords import pwd_context

PROJECT_ID = 15
PASSWORD = "Test@2026"
ACCOUNTS = [
    ("t_chief", "测试-总监理工程师", UserRole.CHIEF_SUPERVISOR.value),
    ("t_special", "测试-专业监理工程师", UserRole.SPECIAL_SUPERVISOR.value),
    ("t_inspector", "测试-监理员", UserRole.INSPECTOR.value),
]

async def main():
    async with async_session() as db:
        for username, name, role in ACCOUNTS:
            user = (await db.execute(select(User).where(User.username == username))).scalars().first()
            if not user:
                user = User(username=username, real_name=name, role=role, audit_status="approved",
                            password_hash=pwd_context.hash(PASSWORD), project_id=PROJECT_ID)
                db.add(user)
                await db.flush()
                print("CREATED", username, role, user.id)
            else:
                user.role = role
                user.audit_status = "approved"
                user.password_hash = pwd_context.hash(PASSWORD)
                print("UPDATED", username, role, user.id)
            member = (await db.execute(select(ProjectMember).where(
                ProjectMember.project_id == PROJECT_ID,
                ProjectMember.user_id == user.id,
            ))).scalars().first()
            if member:
                member.role = role
            else:
                db.add(ProjectMember(project_id=PROJECT_ID, user_id=user.id, role=role))
        await db.commit()
        print("DONE")

asyncio.run(main())
