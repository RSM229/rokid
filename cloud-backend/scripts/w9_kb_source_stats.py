"""W9-B KB chunk 引用形态只读统计（容器内，纯 SQL）。"""
from __future__ import annotations

import asyncio

from sqlalchemy import text

from app.database import engine


async def main() -> None:
    try:
        async with engine.connect() as conn:
            rows = (await conn.execute(text(
                "SELECT source_type, COUNT(*) AS n, COUNT(DISTINCT source_id) AS d "
                "FROM kb_chunks GROUP BY source_type ORDER BY n DESC"
            ))).all()
            print("source_type distribution:")
            for r in rows:
                print(f"  {r[0]} n={r[1]} distinct_source_id={r[2]}")

            print("samples:")
            samples = (await conn.execute(text(
                "SELECT source_type, source_id, source_name FROM kb_chunks ORDER BY id LIMIT 8"
            ))).all()
            for r in samples:
                print(f"  type={r[0]} id={r[1]!r} name={r[2]!r}")

            nulls = (await conn.execute(text(
                "SELECT COUNT(*) AS total, COUNT(kb_id) AS kb, COUNT(project_id) AS project, "
                "COUNT(source_name) AS name FROM kb_chunks"
            ))).one()
            print(f"kb_chunks total={nulls[0]} kb_id_nonnull={nulls[1]} project_id_nonnull={nulls[2]} source_name_nonnull={nulls[3]}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
