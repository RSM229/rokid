"""W9-B entity-read 全量影子对比（只读，容器内）。

对 knowledge_doc 的所有 mapped 行：
  path-read: read_source(source_id)
  entity-path-read: read_source(_relative_kb_path(d.path))
比较正文/名称/分块数。

不逐条开 DB session；一次查询全部路径。
"""
from __future__ import annotations

import argparse
import time

from sqlalchemy import text

from app.services import rag_index


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    session = rag_index.get_sync_session()
    try:
        sql = (
            "SELECT c.source_id, c.source_entity_id, d.path FROM kb_chunks c "
            "JOIN knowledge_documents d ON d.id = c.source_entity_id "
            "WHERE c.source_type = 'knowledge_doc' "
            "GROUP BY c.source_id, c.source_entity_id, d.path"
        )
        if args.limit:
            sql += f" LIMIT {int(args.limit)}"
        rows = session.execute(text(sql)).all()
    finally:
        session.close()

    started = time.perf_counter()
    matched = mismatched = missing = rel_none = 0
    for index, (source_id, entity_id, path) in enumerate(rows, 1):
        by_path = rag_index.read_source(source_id)
        relative = rag_index._relative_kb_path(path)
        if not relative:
            rel_none += 1
            print(f"REL_NONE sid={source_id!r} eid={entity_id} path={path!r}")
            continue
        by_entity_path = rag_index.read_source(relative)
        if by_path is None or by_entity_path is None:
            missing += 1
            print(f"MISSING sid={source_id!r} eid={entity_id} rel={relative!r}")
            continue
        same = (
            by_path.get("text") == by_entity_path.get("text")
            and by_path.get("source_name") == by_entity_path.get("source_name")
            and by_path.get("chunks") == by_entity_path.get("chunks")
        )
        if same:
            matched += 1
        else:
            mismatched += 1
            if mismatched <= 20:
                print(f"MISMATCH sid={source_id!r} eid={entity_id} rel={relative!r}")
        if index % 500 == 0:
            print(f"progress={index}/{len(rows)} matched={matched} mismatched={mismatched}")

    elapsed = time.perf_counter() - started
    print(
        f"total={len(rows)} matched={matched} mismatched={mismatched} "
        f"missing={missing} rel_none={rel_none} elapsed={elapsed:.1f}s"
    )


if __name__ == "__main__":
    main()
