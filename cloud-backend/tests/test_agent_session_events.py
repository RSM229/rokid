"""会话事件日志：当前会话隔离、surface 投影、草稿状态派生。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_session_events_")
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db").replace("\\", "/")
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
                if db.get_bind().dialect.name != "sqlite":
                    raise RuntimeError(
                        "session event tests must use SQLite, got "
                        + db.get_bind().dialect.name
                    )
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

    def test_compaction_transaction_stores_checkpoint_and_full_summary(self):
        async def inner(db):
            for index in range(1, 4):
                await se.append_event(
                    db, user_id=5, project_id=16, conversation_id="C2",
                    type_="user/message", data={"text": f"第{index}条"},
                    turn=1, source_kind="user", surface_op="append",
                )
            summary = "## 会话目标\n- 保留目标\n" + "x" * 3000 + "\nSUMMARY_TAIL"
            shadowed = await se.compact_session(
                db, user_id=5, project_id=16, conversation_id="C2",
                summary=summary, checkpoint_id="cmp-1", summary_source="model",
                trigger="pressure", retained_seqs=[3], token_before=5000,
                token_after=1200, model="fake-model", usage={"prompt_tokens": 10},
                context_window=128000,
            )
            self.assertEqual(shadowed, 2)  # seq 3 被 retained
            events = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="C2",
            )
            compact = [event for event in events if event.type == "session/compact"][-1]
            data = compact.data_json
            self.assertEqual(data["checkpoint_id"], "cmp-1")
            self.assertEqual(data["summary_source"], "model")
            self.assertEqual(data["trigger"], "pressure")
            self.assertEqual(data["retained_seqs"], [3])
            self.assertEqual(data["token_before"], 5000)
            self.assertEqual(data["token_after"], 1200)
            self.assertEqual(data["context_window"], 128000)
            self.assertGreater(len(data["summary"]), 2000)
            surface = se.derive_surface(events, limit=20)
            compact_text = next(item["text"] for item in surface if item["source"] == "compact")
            self.assertIn("SUMMARY_TAIL", compact_text)

        self._run(inner)

    def test_compaction_checkpoint_is_idempotent(self):
        async def inner(db):
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="C3",
                type_="user/message", data={"text": "旧消息"},
                turn=1, source_kind="user", surface_op="append",
            )
            first = await se.compact_session(
                db, user_id=5, project_id=16, conversation_id="C3",
                summary="## 会话目标\n- x", checkpoint_id="same",
            )
            second = await se.compact_session(
                db, user_id=5, project_id=16, conversation_id="C3",
                summary="## 会话目标\n- x", checkpoint_id="same",
            )
            self.assertGreater(first, 0)
            self.assertEqual(second, 0)
            events = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="C3",
            )
            self.assertEqual(
                len([event for event in events if event.type == "session/compact"]), 1,
            )

        self._run(inner)

    def test_recompaction_supersedes_prior_checkpoint(self):
        async def inner(db):
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="C4",
                type_="user/message", data={"text": "第一段"},
                turn=1, source_kind="user", surface_op="append",
            )
            await se.compact_session(
                db, user_id=5, project_id=16, conversation_id="C4",
                summary="OLD_SUMMARY", checkpoint_id="old",
            )
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="C4",
                type_="user/message", data={"text": "第二段"},
                turn=2, source_kind="user", surface_op="append",
            )
            await se.compact_session(
                db, user_id=5, project_id=16, conversation_id="C4",
                summary="NEW_SUMMARY", checkpoint_id="new",
            )
            events = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="C4",
            )
            surface = se.derive_surface(events, limit=20)
            summaries = [item["text"] for item in surface if item["source"] == "compact"]
            self.assertEqual(summaries, ["NEW_SUMMARY"])
            self.assertNotIn("OLD_SUMMARY", " ".join(item["text"] for item in surface))

        self._run(inner)

    def test_search_and_compact_are_session_scoped(self):
        async def inner(db):
            for conv in ("S1", "S2"):
                await se.append_event(
                    db, user_id=5, project_id=16, conversation_id=conv,
                    type_="user/message", data={"text": "火村社区马路三"},
                    turn=1, source_kind="user", surface_op="append",
                )
            await db.flush()
            events = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="S1",
            )
            self.assertEqual(len(se.search_events(events, "火村")), 1)
            shadowed = await se.compact_session(
                db, user_id=5, project_id=16, conversation_id="S1",
                summary="已确认部位为火村社区马路三",
            )
            self.assertEqual(shadowed, 1)
            await db.flush()
            events2 = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="S1",
            )
            self.assertEqual(len(events2), 2)
            self.assertEqual(events2[-1].type, "session/compact")
            self.assertIn("火村社区马路三", se.render_context_block(events2))
        self._run(inner)

    def test_injection_source_is_never_rendered_as_user_statement(self):
        async def inner(db):
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="I",
                type_="context/inject",
                data={"source": "watermark", "text": "水印：2026-12-02 火村社区"},
                source_kind="watermark",
            )
            await db.flush()
            events = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="I",
            )
            block = se.render_context_block(events)
            self.assertIn("注入|来源=watermark", block)
            self.assertNotIn("[用户|来源=user]", block)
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


    def test_compaction_user_checkpoint_shadows_tool_call(self):
        async def inner(db):
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="U",
                type_="user/message", data={"text": "查记录"},
                turn=1, source_kind="user", surface_op="append",
            )
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="U",
                type_="assistant/tool_call",
                data={"tool": "query_work_records", "tool_call_id": "call-1", "args": {}},
                turn=1, source_kind="agent",
            )
            await se.append_event(
                db, user_id=5, project_id=16, conversation_id="U",
                type_="tool/result",
                data={"tool": "query_work_records", "tool_call_id": "call-1", "result": {}},
                turn=1, source_kind="tool", surface_op="append",
            )
            await se.compact_session(
                db, user_id=5, project_id=16, conversation_id="U",
                summary="## 会话目标\n- 查记录", checkpoint_id="cmp-user",
                checkpoint_role="user", retained_seqs=[],
            )
            events = await se.load_events(
                db, user_id=5, project_id=16, conversation_id="U",
            )
            compact = [event for event in events if event.type == "session/compact"][-1]
            self.assertEqual(compact.data_json["role"], "user")
            self.assertIn(2, compact.data_json["shadowed_seqs"])  # assistant/tool_call
            surface = se.derive_surface(events, limit=10)
            item = next(item for item in surface if item["source"] == "compact")
            self.assertEqual(item["role"], "user")
        self._run(inner)


if __name__ == "__main__":
    unittest.main(verbosity=2)
