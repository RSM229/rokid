import asyncio
import unittest
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.agent_draft import AgentRequestTrace
from app.models.agent_session_event import AgentSessionEvent
from app.services import agent_run_state


class AgentRunStateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(AgentRequestTrace.__table__.create)
            await conn.run_sync(AgentSessionEvent.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def _insert(self, **values):
        async with self.session_factory() as db:
            values.setdefault("endpoint", "/api/agent/runtime/chat")
            row = AgentRequestTrace(**values)
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return row.id

    async def test_claim_creates_running_trace(self):
        async with self.session_factory() as db:
            outcome = await agent_run_state.claim_run(
                db, user_id=11, project_id=None, conversation_id="wx-1",
                request_id="req-1",
            )
        self.assertEqual(outcome.kind, "claimed")
        self.assertEqual(outcome.trace.status, "running")
        self.assertEqual(outcome.trace.conversation_id, "wx-1")

    async def test_completed_request_id_replays(self):
        await self._insert(
            request_id="req-done", user_id=11, project_id=None,
            conversation_id="wx-1", status="completed",
            result_json='{"reply":"done"}',
            started_at=datetime.now(), updated_at=datetime.now(),
            finished_at=datetime.now(),
        )
        async with self.session_factory() as db:
            outcome = await agent_run_state.claim_run(
                db, user_id=11, project_id=None, conversation_id="wx-1",
                request_id="req-done",
            )
        self.assertEqual(outcome.kind, "replay")
        self.assertEqual(outcome.trace.status, "completed")
        self.assertIn("done", outcome.trace.result_json)

    async def test_running_request_id_conflicts(self):
        await self._insert(
            request_id="req-run", user_id=11, project_id=None,
            conversation_id="wx-1", status="running",
            started_at=datetime.now(), updated_at=datetime.now(),
        )
        async with self.session_factory() as db:
            outcome = await agent_run_state.claim_run(
                db, user_id=11, project_id=None, conversation_id="wx-1",
                request_id="req-run",
            )
        self.assertEqual(outcome.kind, "conflict")
        self.assertEqual(outcome.reason, "running")

    async def test_waiting_replays_and_failed_conflicts(self):
        await self._insert(
            request_id="req-wait", user_id=11, project_id=None,
            conversation_id="wx-1", status="waiting",
            started_at=datetime.now(), updated_at=datetime.now(),
        )
        await self._insert(
            request_id="req-fail", user_id=11, project_id=None,
            conversation_id="wx-2", status="failed",
            started_at=datetime.now(), updated_at=datetime.now(),
            finished_at=datetime.now(),
        )
        async with self.session_factory() as db:
            waiting = await agent_run_state.claim_run(
                db, user_id=11, project_id=None, conversation_id="wx-1",
                request_id="req-wait",
            )
            failed = await agent_run_state.claim_run(
                db, user_id=11, project_id=None, conversation_id="wx-2",
                request_id="req-fail",
            )
        self.assertEqual(waiting.kind, "replay")
        self.assertEqual(failed.kind, "conflict")
        self.assertEqual(failed.reason, "failed")

    async def test_stale_active_run_is_failed_then_replaced(self):
        old_id = await self._insert(
            request_id="req-old", user_id=11, project_id=None,
            conversation_id="wx-stale", status="running",
            started_at=datetime.now() - timedelta(hours=1),
            updated_at=datetime.now() - timedelta(hours=1),
        )
        async with self.session_factory() as db:
            outcome = await agent_run_state.claim_run(
                db, user_id=11, project_id=None, conversation_id="wx-stale",
                request_id="req-new", stale_seconds=60,
            )
        self.assertEqual(outcome.kind, "claimed")
        async with self.session_factory() as db:
            old = await db.get(AgentRequestTrace, old_id)
        self.assertEqual(old.status, "failed")
        self.assertEqual(old.error_stage, "stale")
        self.assertIsNotNone(old.finished_at)

    async def test_concurrent_claims_have_one_winner(self):
        async def claim(req: str):
            async with self.session_factory() as db:
                return await agent_run_state.claim_run(
                    db, user_id=11, project_id=None, conversation_id="wx-concurrent",
                    request_id=req,
                )

        outcomes = await asyncio.gather(claim("req-a"), claim("req-b"))
        kinds = sorted(item.kind for item in outcomes)
        self.assertEqual(kinds, ["claimed", "conflict"])

    async def test_active_run_returns_running_and_marks_stale(self):
        running_id = await self._insert(
            request_id="req-active", user_id=11, project_id=None,
            conversation_id="wx-active", status="running",
            started_at=datetime.now(), updated_at=datetime.now(),
        )
        async with self.session_factory() as db:
            row = await agent_run_state.active_run(
                db, user_id=11, project_id=None, conversation_id="wx-active",
            )
        self.assertEqual(row.id, running_id)

        stale_id = await self._insert(
            request_id="req-stale-active", user_id=11, project_id=None,
            conversation_id="wx-stale-active", status="running",
            started_at=datetime.now() - timedelta(hours=1),
            updated_at=datetime.now() - timedelta(hours=1),
        )
        async with self.session_factory() as db:
            row = await agent_run_state.active_run(
                db, user_id=11, project_id=None, conversation_id="wx-stale-active",
                stale_seconds=60,
            )
        self.assertIsNone(row)
        async with self.session_factory() as db:
            stale = await db.get(AgentRequestTrace, stale_id)
        self.assertEqual(stale.status, "failed")
        self.assertEqual(stale.error_stage, "stale")

    async def test_request_cancel_sets_flag_once(self):
        trace_id = await self._insert(
            request_id="req-cancel", user_id=11, project_id=None,
            conversation_id="wx-cancel", status="running",
            started_at=datetime.now(), updated_at=datetime.now(),
        )
        async with self.session_factory() as db:
            row = await agent_run_state.request_cancel(
                db, user_id=11, project_id=None, request_id="req-cancel",
            )
            self.assertEqual(row.status, "running")
            self.assertTrue(row.cancel_requested)
            self.assertTrue(await agent_run_state.is_cancel_requested(
                db, user_id=11, request_id="req-cancel",
            ))
        async with self.session_factory() as db:
            row = await db.get(AgentRequestTrace, trace_id)
        self.assertTrue(row.cancel_requested)
