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

    async def test_stale_same_request_id_is_taken_over(self):
        """同一 request_id 过期后重发应接管重跑，而不是返回 409。"""
        row_id = await self._insert(
            request_id="req-stale-same", user_id=11, project_id=None,
            conversation_id="wx-stale-same", status="running",
            started_at=datetime.now() - timedelta(hours=1),
            updated_at=datetime.now() - timedelta(hours=1),
        )
        async with self.session_factory() as db:
            outcome = await agent_run_state.claim_run(
                db, user_id=11, project_id=None, conversation_id="wx-stale-same",
                request_id="req-stale-same", stale_seconds=60,
            )
        self.assertEqual(outcome.kind, "claimed")
        self.assertIsNotNone(outcome.trace)
        self.assertEqual(outcome.trace.id, row_id)
        self.assertEqual(outcome.trace.status, "running")

    async def test_concurrent_stale_takeover_has_one_winner(self):
        """同一条 stale 行被两个重发同时命中时，只能有一个接管成功。"""
        await self._insert(
            request_id="req-stale-race", user_id=11, project_id=None,
            conversation_id="wx-stale-race", status="running",
            started_at=datetime.now() - timedelta(hours=1),
            updated_at=datetime.now() - timedelta(hours=1),
        )

        async def claim():
            async with self.session_factory() as db:
                return await agent_run_state.claim_run(
                    db, user_id=11, project_id=None, conversation_id="wx-stale-race",
                    request_id="req-stale-race", stale_seconds=60,
                )

        outcomes = await asyncio.gather(claim(), claim())
        kinds = sorted(item.kind for item in outcomes)
        self.assertEqual(kinds, ["claimed", "conflict"])
        conflict = next(item for item in outcomes if item.kind == "conflict")
        self.assertEqual(conflict.reason, "running")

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

    async def test_duplicate_insert_after_progress_race_returns_conflict_not_500(self):
        """🔴 2026-12-10：三副本下 progress 先插了同一 request_id 的 trace 行，
        claim 的 INSERT 撞唯一索引 1062 时必须按已存在行处理（conflict），
        绝不向上抛 IntegrityError 导致 chat 500。
        序列：SELECT miss → INSERT → commit 撞 1062 → rollback → 重查命中
        running 行（progress 已提交）→ conflict。"""
        from sqlalchemy import delete
        from sqlalchemy.exc import IntegrityError
        rid = "agent-chat-race-1"
        calls = {"commit_n": 0}

        class _FakeDB:
            def __init__(self, real, factory):
                self._real = real
                self._factory = factory
            def add(self, obj):
                return self._real.add(obj)
            async def execute(self, *a, **k):
                return await self._real.execute(*a, **k)
            async def commit(self):
                calls["commit_n"] += 1
                if calls["commit_n"] == 1:
                    await self._real.rollback()
                    # 竞态对手方：progress 副本此刻提交了同一 request_id 行
                    async with self._factory() as db2:
                        db2.add(AgentRequestTrace(
                            request_id=rid, user_id=11, project_id=None,
                            conversation_id="wx-race", status="running",
                            endpoint="/api/agent/runtime/chat",
                            started_at=datetime.now(), updated_at=datetime.now(),
                        ))
                        await db2.commit()
                    raise IntegrityError(
                        "dup", None, Exception("(1062, 'Duplicate entry')"))
                await self._real.commit()
            async def rollback(self):
                await self._real.rollback()
            def get_bind(self):
                return self._real.get_bind()

        async with self.session_factory() as db0:
            await db0.execute(
                delete(AgentRequestTrace).where(AgentRequestTrace.request_id == rid))
            await db0.commit()

        async with self.session_factory() as real_db:
            fake = _FakeDB(real_db, self.session_factory)
            outcome = await agent_run_state.claim_run(
                fake, user_id=11, project_id=None, conversation_id="wx-race",
                request_id=rid,
            )
        self.assertEqual(outcome.kind, "conflict")
        self.assertEqual(outcome.reason, "running")
        self.assertEqual(outcome.trace.request_id, rid)

    async def test_duplicate_insert_recheck_miss_reraises_integrity(self):
        """撞 1062 且重查仍无行（极端：行又被删）→ 原样重抛 IntegrityError，不吞。"""
        from sqlalchemy import delete
        from sqlalchemy.exc import IntegrityError
        rid = "agent-chat-race-ghost"
        calls = {"commit_n": 0}

        class _FakeDB:
            def __init__(self, real):
                self._real = real
            def add(self, obj):
                return self._real.add(obj)
            async def execute(self, *a, **k):
                return await self._real.execute(*a, **k)
            async def commit(self):
                calls["commit_n"] += 1
                if calls["commit_n"] == 1:
                    await self._real.rollback()
                    raise IntegrityError(
                        "dup", None, Exception("(1062, 'Duplicate entry')"))
                await self._real.commit()
            async def rollback(self):
                await self._real.rollback()
            def get_bind(self):
                return self._real.get_bind()

        async with self.session_factory() as db0:
            await db0.execute(
                delete(AgentRequestTrace).where(AgentRequestTrace.request_id == rid))
            await db0.commit()

        with self.assertRaises(IntegrityError):
            async with self.session_factory() as real_db:
                fake = _FakeDB(real_db)
                await agent_run_state.claim_run(
                    fake, user_id=11, project_id=None, conversation_id="wx-ghost",
                    request_id=rid,
                )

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
