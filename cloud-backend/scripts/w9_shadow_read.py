"""W9-B 影子读审计（只读，容器内）。

对每个已知 source_type：
  - 有多少 source_entity_id 为空；
  - 有多少指向不存在的实体（orphan）；
  - 有多少与 source_id 不一致（mismatch）；
  - 有多少同一实体对应多个 source_id（duplicate）。

不做查询切换、不修数据。
"""
from __future__ import annotations

import asyncio

from sqlalchemy import text

from app.database import engine

CHECKS = [
    {
        "source_type": "knowledge_doc",
        "table": "knowledge_documents",
        "mismatch": "NOT EXISTS (SELECT 1 FROM knowledge_documents d "
                    "WHERE d.id = c.source_entity_id AND d.path LIKE CONCAT('%', c.source_id))",
    },
    {
        "source_type": "work_record",
        "table": "work_records",
        "mismatch": "NOT EXISTS (SELECT 1 FROM work_records w "
                    "WHERE w.id = c.source_entity_id "
                    "AND c.source_id REGEXP '^[0-9]+$' AND CAST(c.source_id AS UNSIGNED) = w.id)",
    },
    {
        "source_type": "document",
        "table": "documents",
        "mismatch": "NOT EXISTS (SELECT 1 FROM documents d "
                    "WHERE d.id = c.source_entity_id "
                    "AND c.source_id REGEXP '^[0-9]+$' AND CAST(c.source_id AS UNSIGNED) = d.id)",
    },
    {
        "source_type": "note",
        "table": "notes",
        "mismatch": "NOT EXISTS (SELECT 1 FROM notes n "
                    "WHERE n.id = c.source_entity_id "
                    "AND c.source_id REGEXP '^[0-9]+$' AND CAST(c.source_id AS UNSIGNED) = n.id)",
    },
    {
        "source_type": "kg_entity",
        "table": "kg_entities",
        "mismatch": "NOT EXISTS (SELECT 1 FROM kg_entities e "
                    "WHERE e.id = c.source_entity_id "
                    "AND c.source_id REGEXP '^[0-9]+$' AND CAST(c.source_id AS UNSIGNED) = e.id)",
    },
    {
        "source_type": "kg_checkpoint",
        "table": "kg_entities",
        "mismatch": "NOT EXISTS (SELECT 1 FROM kg_entities e "
                    "WHERE e.id = c.source_entity_id "
                    "AND c.source_id REGEXP '^[0-9]+$' AND CAST(c.source_id AS UNSIGNED) = e.id)",
    },
]


async def main() -> None:
    try:
        async with engine.connect() as conn:
            for check in CHECKS:
                stype = check["source_type"]
                table = check["table"]
                total = (await conn.execute(text(
                    "SELECT COUNT(*) FROM kb_chunks WHERE source_type = :t"
                ), {"t": stype})).scalar() or 0
                nulls = (await conn.execute(text(
                    "SELECT COUNT(*) FROM kb_chunks WHERE source_type = :t AND source_entity_id IS NULL"
                ), {"t": stype})).scalar() or 0
                orphan = (await conn.execute(text(
                    f"SELECT COUNT(*) FROM kb_chunks c WHERE c.source_type = :t "
                    f"AND c.source_entity_id IS NOT NULL "
                    f"AND NOT EXISTS (SELECT 1 FROM {table} e WHERE e.id = c.source_entity_id)"
                ), {"t": stype})).scalar() or 0
                mismatch = (await conn.execute(text(
                    f"SELECT COUNT(*) FROM kb_chunks c WHERE c.source_type = :t "
                    f"AND c.source_entity_id IS NOT NULL AND {check['mismatch']}"
                ), {"t": stype})).scalar() or 0
                dup = (await conn.execute(text(
                    "SELECT COUNT(*) FROM ("
                    "SELECT source_entity_id FROM kb_chunks "
                    "WHERE source_type = :t AND source_entity_id IS NOT NULL "
                    "GROUP BY source_entity_id HAVING COUNT(DISTINCT source_id) > 1"
                    ") x"
                ), {"t": stype})).scalar() or 0
                print(
                    f"{stype:14s} total={total:<6} null={nulls:<6} "
                    f"orphan={orphan:<4} mismatch={mismatch:<4} dup_entity={dup}"
                )
            severe = (await conn.execute(text(
                "SELECT COUNT(*) FROM kb_chunks WHERE source_type='severe_defect'"
            ))).scalar() or 0
            print(f"severe_defect  total={severe} (external checklist id; not mapped)")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
