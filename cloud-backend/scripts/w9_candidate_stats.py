"""W9-B 候选域只读统计（容器内，纯 SQL）。

用法：python scripts/w9_candidate_stats.py
"""
from __future__ import annotations

import asyncio

from sqlalchemy import text

from app.database import engine


async def scalar(conn, sql: str) -> int:
    return int((await conn.execute(text(sql))).scalar() or 0)


async def main() -> None:
    try:
        async with engine.connect() as conn:
            pm_total = await scalar(conn, "SELECT COUNT(*) FROM project_members")
            pm_role = await scalar(conn, "SELECT COUNT(role) FROM project_members")
            pm_extra = await scalar(conn, "SELECT COUNT(extra_roles) FROM project_members")
            unknown_roles = (await conn.execute(text(
                "SELECT DISTINCT pm.role FROM project_members pm "
                "LEFT JOIN roles r ON pm.role = r.`key` "
                "WHERE pm.role IS NOT NULL AND r.id IS NULL LIMIT 10"
            ))).scalars().all()

            wr_total = await scalar(conn, "SELECT COUNT(*) FROM work_records")
            wr_name = await scalar(conn, "SELECT COUNT(station_project_name) FROM work_records")

            doc_total = await scalar(conn, "SELECT COUNT(*) FROM documents")
            doc_form = await scalar(conn, "SELECT COUNT(form_code) FROM documents")

            kb_total = await scalar(conn, "SELECT COUNT(*) FROM kb_chunks")
            kb_source = await scalar(conn, "SELECT COUNT(source_id) FROM kb_chunks")

        print(f"project_members total={pm_total} role={pm_role} extra_roles={pm_extra} unknown_roles={list(unknown_roles)}")
        print(f"work_records total={wr_total} station_project_name={wr_name}")
        print(f"documents total={doc_total} form_code={doc_form}")
        print(f"kb_chunks total={kb_total} source_id={kb_source}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
