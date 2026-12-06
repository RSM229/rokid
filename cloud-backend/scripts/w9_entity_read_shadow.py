"""W9-B entity-read 影子对比（只读，容器内）。

对 knowledge_doc 的 mapped 行抽样：
  path-read: read_source(source_id)
  entity-read: read_source_by_entity(source_entity_id)
比较正文/名称/分块数。
"""
from __future__ import annotations

from sqlalchemy import text

from app.services import rag_index


def main() -> None:
    session = rag_index.get_sync_session()
    try:
        rows = session.execute(text(
            "SELECT c.source_id, c.source_entity_id, d.path FROM kb_chunks c "
            "JOIN knowledge_documents d ON d.id = c.source_entity_id "
            "WHERE c.source_type = 'knowledge_doc' "
            "GROUP BY c.source_id, c.source_entity_id, d.path LIMIT 40"
        )).all()
    finally:
        session.close()

    matched = mismatched = missing = 0
    for source_id, entity_id, path in rows:
        by_path = rag_index.read_source(source_id)
        by_entity = rag_index.read_source_by_entity(int(entity_id))
        if by_path is None or by_entity is None:
            missing += 1
            print(f"MISSING sid={source_id!r} eid={entity_id} path={path!r}")
            continue
        same = (
            by_path.get("text") == by_entity.get("text")
            and by_path.get("source_name") == by_entity.get("source_name")
            and by_path.get("chunks") == by_entity.get("chunks")
        )
        if same:
            matched += 1
        else:
            mismatched += 1
            print(f"MISMATCH sid={source_id!r} eid={entity_id}")

    print(f"sample={len(rows)} matched={matched} mismatched={mismatched} missing={missing}")


if __name__ == "__main__":
    main()
