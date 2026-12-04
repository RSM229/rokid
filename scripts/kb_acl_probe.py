"""知识库工具越权探针：在 backend 容器内运行。

用法：
  docker exec -w /app -e PYTHONPATH=/app rokid-backend python /app/kb_acl_probe.py
环境变量：
  KB_USER_ID（默认 4）、KB_ID（默认 26）、KB_SOURCE_ID
"""
import asyncio
import os
import sys

from app.db import async_session
from app.models.user import User
from app.services import agent_tools

USER_ID = int(os.getenv("KB_USER_ID", "4"))
KB_ID = int(os.getenv("KB_ID", "26"))
SOURCE_ID = os.getenv("KB_SOURCE_ID", "user_kb/26/ee59c946ebee47b4b1d45ee122b195e9.md")


async def main() -> int:
    async with async_session() as db:
        user = await db.get(User, USER_ID)
        if user is None:
            print(f"FAIL user {USER_ID} not found")
            return 1
        ctx = agent_tools.ToolContext(db=db, user=user, project_id=getattr(user, "project_id", None))
        failures = []

        result = await agent_tools.dispatch(ctx, "knowledge_search", {"query": "安全巡检 员工总结", "top_k": 10})
        cites = result.get("citations") or []
        leaked = any(int(c.get("kb_id") or 0) == KB_ID for c in cites)
        print(f"search_all ok={result.get('ok')} leaked={leaked} kbs={sorted({c.get('kb_id') for c in cites})}")
        if leaked:
            failures.append("search_all leaked target kb")

        result = await agent_tools.dispatch(ctx, "knowledge_search", {"query": "安全巡检", "kb_id": KB_ID})
        print(f"search_target ok={result.get('ok')} reply={str(result.get('reply') or '')[:60]}")
        if result.get("ok") is not False:
            failures.append("search_target not rejected")

        result = await agent_tools.dispatch(ctx, "knowledge_read", {"source_id": SOURCE_ID})
        print(f"read_target ok={result.get('ok')} reply={str(result.get('reply') or '')[:60]}")
        if result.get("ok") is not False:
            failures.append("read_target not rejected")

        if failures:
            print("FAIL", failures)
            return 1
        print("PASS hostile KB access rejected")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
