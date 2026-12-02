"""会话事件日志：当前会话隔离、surface 投影、草稿状态派生。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_session_events_")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db").replace("\\", "/"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402
from sqlalchemy import delete  # noqa: E402

from app.db import Base  # noqa: E402
from app.models.agent_session_event import AgentSessionEvent  # noqa: E402
from app.services import agent_session_events as se  # noqa: E402


class SessionEventTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_async_engine(os.environ["DATABASE_URL"])

    def tearDown(self):
        asyncio.run(self.engine.dispose())

    def _run(self, fn):
        async def main():
            async with self.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                await conn.execute(delete(AgentSessionEvent))
            from sqlalchemy.ext.asyncio import AsyncSession

            async with AsyncSession(self.engine) as db:
                return await fn(db)
        return asyncio.run(main())

    def test_context_is_scoped_to_current_conversation(self):
        async def inner(db):
            for conv, text in (("A", "记一条旁站"), ("B", "记录验收工作")):
                await se.append_event(
                    db, user_id=5, project_id=16, conversation_id=conv,
                    type_="user/message", data={"text": text, "source": "user"},
                    turn=1, source_kind="user", surface_op="append",
                )
            await db.flush()
            a = await se.context_block(db, user_id=5, project_id=16, conversation_id="A")
            b = await se.context_block(db, user_id=5, project_id=16, conversation_id="B")
            self.assertIn("记一条旁站", a)
            self.assertNotIn("记录验收工作", a)
            self.assertIn("记录验收工作", b)
            self.assertNotIn("记一条旁站", b)
        self._run(inner)

    def test_compact_replace_shadows_old_surface_but_keeps_user_messages(self):
        async def inner(db):
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="C",
                type_="user/message", data={"text": "旧诉求", "source": "user"},
                turn=1, source_kind="user", surface_op="append",
            )
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="C",
                type_="assistant/message", data={"text": "旧回复"},
                turn=1, source_kind="agent", surface_op="append",
            )
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="C",
                type_="session/compact",
                data={"summary": "已完成旧任务", "shadowed_seqs": [1, 2]},
                source_kind="system",
            )
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="C",
                type_="user/message", data={"text": "新诉求", "source": "user"},
                turn=2, source_kind="user", surface_op="append",
            )
            await db.flush()
            events = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="C",
            )
            self.assertEqual(len(events), 4)
            surface = se.derive_surface(events)
            texts = [item["text"] for item in surface]
            self.assertNotIn("旧回复", texts)
            self.assertIn("已完成旧任务", " ".join(texts) or "")
            self.assertIn("新诉求", texts)
        self._run(inner)

    def test_draft_state_is_derived_not_guessed_from_history(self):
        async def inner(db):
            for type_, data in (
                ("draft/start", {"record_type": "巡视"}),
                ("draft/update", {"section": "1#楼"}),
                ("draft/commit", {"doc_id": 9}),
            ):
                await se.append_event(
                    db, user_id=5, project_id=16, conversation_id="D",
                    type_=type_, data=data, turn=1, source_kind="agent",
                )
            await db.flush()
            events = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="D",
            )
            self.assertIsNone(se.derive_draft(events))
        self._run(inner)


if __name__ == "__main__":
    unittest.main(verbosity=2)
