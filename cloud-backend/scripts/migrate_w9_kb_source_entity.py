"""W9-B：kb_chunks.source_entity_id expand/backfill（MySQL）。

用法：
  python scripts/migrate_w9_kb_source_entity.py --dry-run
  python scripts/migrate_w9_kb_source_entity.py --yes

只做 expand：
  - 加 nullable source_entity_id + 索引；
  - 回填 knowledge_doc/work_record/document/note；
  - 不删 source_id，不改 API/读路径。
未知 source_type 保持 NULL，后续单独处理。
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import text

from app.database import engine

UPDATES = [
    (
        "knowledge_doc:user_kb",
        "UPDATE kb_chunks c JOIN documents d "
        "ON d.id = CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(c.source_id, 'document_', -1), '_r', 1) AS UNSIGNED) "
        "SET c.source_entity_id = d.id "
        "WHERE c.source_type = 'knowledge_doc' AND c.source_id LIKE 'user_kb/%' "
        "AND c.source_id REGEXP 'document_[0-9]+_r[0-9]+' AND c.source_entity_id IS NULL",
        "SELECT COUNT(*) FROM kb_chunks c JOIN documents d "
        "ON d.id = CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(c.source_id, 'document_', -1), '_r', 1) AS UNSIGNED) "
        "WHERE c.source_type = 'knowledge_doc' AND c.source_id LIKE 'user_kb/%' "
        "AND c.source_id REGEXP 'document_[0-9]+_r[0-9]+'",
        "SELECT COUNT(*) FROM kb_chunks WHERE source_type = 'knowledge_doc' AND source_id LIKE 'user_kb/%' AND source_id REGEXP 'document_[0-9]+_r[0-9]+'",
    ),
    (
        "knowledge_doc:builtin",
        "UPDATE kb_chunks c JOIN knowledge_documents d "
        "ON d.filename = SUBSTRING_INDEX(c.source_id, '/', -1) AND d.kb_id = c.kb_id "
        "SET c.source_entity_id = d.id "
        "WHERE c.source_type = 'knowledge_doc' AND c.source_id NOT LIKE 'user_kb/%' "
        "AND c.source_entity_id IS NULL",
        "SELECT COUNT(*) FROM kb_chunks c JOIN knowledge_documents d "
        "ON d.filename = SUBSTRING_INDEX(c.source_id, '/', -1) AND d.kb_id = c.kb_id "
        "WHERE c.source_type = 'knowledge_doc' AND c.source_id NOT LIKE 'user_kb/%'",
        "SELECT COUNT(*) FROM kb_chunks WHERE source_type = 'knowledge_doc' AND source_id NOT LIKE 'user_kb/%'",
    ),
    (
        "work_record",
        "UPDATE kb_chunks c JOIN work_records w ON c.source_id = w.id "
        "SET c.source_entity_id = w.id "
        "WHERE c.source_type = 'work_record' AND c.source_entity_id IS NULL",
        "SELECT COUNT(*) FROM kb_chunks c JOIN work_records w "
        "ON c.source_id = w.id WHERE c.source_type = 'work_record'",
        "SELECT COUNT(*) FROM kb_chunks WHERE source_type = 'work_record'",
    ),
    (
        "document",
        "UPDATE kb_chunks c JOIN documents d ON c.source_id = d.id "
        "SET c.source_entity_id = d.id "
        "WHERE c.source_type = 'document' AND c.source_entity_id IS NULL",
        "SELECT COUNT(*) FROM kb_chunks c JOIN documents d "
        "ON c.source_id = d.id WHERE c.source_type = 'document'",
        "SELECT COUNT(*) FROM kb_chunks WHERE source_type = 'document'",
    ),
    (
        "note",
        "UPDATE kb_chunks c JOIN notes n ON c.source_id = n.id "
        "SET c.source_entity_id = n.id "
        "WHERE c.source_type = 'note' AND c.source_entity_id IS NULL",
        "SELECT COUNT(*) FROM kb_chunks c JOIN notes n "
        "ON c.source_id = n.id WHERE c.source_type = 'note'",
        "SELECT COUNT(*) FROM kb_chunks WHERE source_type = 'note'",
    ),
]


async def _index_exists(conn, table: str, index: str) -> bool:
    row = (await conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME = :i"
    ), {"t": table, "i": index})).scalar()
    return bool(row)


async def _col_exists(conn, table: str, column: str) -> bool:
    row = (await conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
    ), {"t": table, "c": column})).scalar()
    return bool(row)


async def _report(conn, has_col: bool) -> None:
    total = (await conn.execute(text("SELECT COUNT(*) FROM kb_chunks"))).scalar() or 0
    print(f"kb_chunks total={total}")
    if not has_col:
        rows = (await conn.execute(text(
            "SELECT source_type, COUNT(*) n FROM kb_chunks GROUP BY source_type ORDER BY n DESC"
        ))).all()
        for source_type, n in rows:
            print(f"  {source_type:16s} n={n:<6} resolved=(column missing)")
        return
    rows = (await conn.execute(text(
        "SELECT source_type, COUNT(*) n, COUNT(source_entity_id) resolved "
        "FROM kb_chunks GROUP BY source_type ORDER BY n DESC"
    ))).all()
    for source_type, n, resolved in rows:
        print(f"  {source_type:16s} n={n:<6} resolved={resolved}")


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()
    if not args.dry_run and not args.yes:
        print("refusing: use --dry-run or --yes")
        return 2
    try:
        async with engine.begin() as conn:
            has_col = await _col_exists(conn, "kb_chunks", "source_entity_id")
            print(f"source_entity_id_exists={has_col}")
            await _report(conn, has_col)
            if args.dry_run:
                for label, _sql, preview, total_sql in UPDATES:
                    matched = (await conn.execute(text(preview))).scalar() or 0
                    total = (await conn.execute(text(total_sql))).scalar() or 0
                    print(f"  {label}: matched={matched}/{total}")
                return 0

            if not has_col:
                await conn.execute(text(
                    "ALTER TABLE kb_chunks ADD COLUMN source_entity_id INT NULL "
                    "COMMENT '解析后的本地实体 id'"
                ))
            if not await _index_exists(conn, "kb_chunks", "ix_kb_chunks_source_entity"):
                await conn.execute(text(
                    "CREATE INDEX ix_kb_chunks_source_entity "
                    "ON kb_chunks (source_type, source_entity_id)"
                ))
            for label, sql, _preview, _total in UPDATES:
                result = await conn.execute(text(sql))
                print(f"  backfilled {label}: rowcount={result.rowcount}")
            await _report(conn, True)
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
