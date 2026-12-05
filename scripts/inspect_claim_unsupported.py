"""诊断 claim-aware 降级：查会话事件，看工具调用与 claim token 是否出现。

用法（容器内）：
  python inspect_claim_unsupported.py TF-01 EV-08 TF-17
"""
from __future__ import annotations

import asyncio
import json
import sys

from sqlalchemy import select

from app.db import async_session
from app.models.agent_session_event import AgentSessionEvent

TOKENS = {
    "TF-01": ["2026-12-05", "14个", "市政监-24"],
    "EV-08": ["14:00", "17:30"],
    "TF-17": ["AQSZ-J-2.5-X", "市政监-11", "rule.routing.taxonomy"],
}


async def main(ids: list[str]) -> None:
    async with async_session() as db:
        for case_id in ids:
            tokens = TOKENS.get(case_id, [])
            rows = (await db.execute(
                select(AgentSessionEvent)
                .where(AgentSessionEvent.conversation_id.like(f"eval-{case_id}-%"))
                .order_by(AgentSessionEvent.id.desc()).limit(80)
            )).scalars().all()
            print("CASE", case_id, "events", len(rows))
            for row in reversed(rows):
                data = row.data_json or {}
                if row.type == "assistant/tool_call":
                    print("  CALL", data.get("tool"))
                elif row.type == "tool/result":
                    blob = json.dumps(data.get("result") or {}, ensure_ascii=False)
                    hits = [token for token in tokens if token in blob]
                    print("  RESULT", data.get("tool"), "chars", len(blob), "hits", hits)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or list(TOKENS)))
