import asyncio
from sqlalchemy import text
from app.db import async_session
from app.services.passwords import pwd_context

PROJECT_ID = 15
PASSWORD = "Test@2026"
ACCOUNTS = [
    ("t_chief", "测试-总监理工程师", "chief_supervisor"),
    ("t_special", "测试-专业监理工程师", "special_supervisor"),
    ("t_inspector", "测试-监理员", "inspector"),
]

async def main():
    async with async_session() as db:
        for username, real_name, role in ACCOUNTS:
            rows = (await db.execute(text("SELECT id FROM users WHERE username=:u ORDER BY id"), {"u": username})).all()
            # 只保留最早一条，清掉失败重跑留下的重复测试账号
            for extra in rows[1:]:
                await db.execute(text("DELETE FROM users WHERE id=:id"), {"id": extra[0]})
            row = rows[0] if rows else None
            pw = pwd_context.hash(PASSWORD)
            if row:
                uid = row[0]
                await db.execute(text(
                    "UPDATE users SET password_hash=:p, real_name=:n, role=:r, project_id=:pid, audit_status='approved', is_active=1 WHERE id=:id"
                ), {"p": pw, "n": real_name, "r": role, "pid": PROJECT_ID, "id": uid})
                print("UPDATED", username, role, uid)
            else:
                await db.execute(text(
                    "INSERT INTO users (username, password_hash, real_name, role, project_id, audit_status, is_active, created_at, updated_at) "
                    "VALUES (:u, :p, :n, :r, :pid, 'approved', 1, NOW(), NOW())"
                ), {"u": username, "p": pw, "n": real_name, "r": role, "pid": PROJECT_ID})
                uid = (await db.execute(text("SELECT id FROM users WHERE username=:u"), {"u": username})).scalar()
                print("CREATED", username, role, uid)
            mem = (await db.execute(text(
                "SELECT id FROM project_members WHERE project_id=:pid AND user_id=:uid"
            ), {"pid": PROJECT_ID, "uid": uid})).first()
            if mem:
                await db.execute(text("UPDATE project_members SET role=:r WHERE id=:id"), {"r": role, "id": mem[0]})
            else:
                await db.execute(text(
                    "INSERT INTO project_members (project_id, user_id, role, joined_at) VALUES (:pid, :uid, :r, NOW())"
                ), {"pid": PROJECT_ID, "uid": uid, "r": role})
        await db.commit()
        print("DONE")

asyncio.run(main())
