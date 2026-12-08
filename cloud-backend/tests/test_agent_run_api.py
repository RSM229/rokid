import asyncio
import os
import tempfile
import unittest
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.main import app
from app.routers.auth import get_current_user
from app.db import get_db
from app.models.agent_draft import AgentRequestTrace
from app.models.agent_session_event import AgentSessionEvent
from app.services import agent_runtime


class FakeUser:
    id = 7
    project_id = None
    username = "run-api"
    real_name = "Run API"

    def has_permission(self, _permission: str) -> bool:
        return True


class AgentRunApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls.db_path = tempfile.mkstemp(suffix=".sqlite")
        os.close(fd)
        cls.engine = create_async_engine(
            f"sqlite+aiosqlite:///{cls.db_path}", poolclass=NullPool,
        )
        async def schema():
            async with cls.engine.begin() as conn:
                await conn.run_sync(AgentRequestTrace.__table__.create)
                await conn.run_sync(AgentSessionEvent.__table__.create)
        asyncio.run(schema())
        cls.session_factory = async_sessionmaker(cls.engine, expire_on_commit=False)

        async def override_db():
            async with cls.session_factory() as db:
                yield db

        app.dependency_overrides[get_current_user] = lambda: FakeUser()
        app.dependency_overrides[get_db] = override_db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)
        asyncio.run(cls.engine.dispose())
        try:
            os.unlink(cls.db_path)
        except OSError:
            pass

    def _insert(self, **values):
        async def run():
            async with self.session_factory() as db:
                values.setdefault("endpoint", "/api/agent/runtime/chat")
                row = AgentRequestTrace(**values)
                db.add(row)
                await db.commit()
                await db.refresh(row)
                return row.id
        return asyncio.run(run())

    def test_active_run_requires_no_trace_and_returns_run(self):
        empty = self.client.get("/api/agent/conversations/wx-api-empty/active-run")
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json(), {"active": False, "run": None})

        self._insert(
            request_id="req-api-active", user_id=7, project_id=None,
            conversation_id="wx-api-1", status="running",
            started_at=datetime.now(), updated_at=datetime.now(),
        )
        response = self.client.get("/api/agent/conversations/wx-api-1/active-run")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["active"])
        self.assertEqual(payload["run"]["request_id"], "req-api-active")
        self.assertEqual(payload["run"]["status"], "running")

    def test_cancel_sets_requested_flag(self):
        self._insert(
            request_id="req-api-cancel", user_id=7, project_id=None,
            conversation_id="wx-api-cancel", status="running",
            started_at=datetime.now(), updated_at=datetime.now(),
        )
        response = self.client.post("/api/agent/requests/req-api-cancel/cancel")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "cancelling")

        async def read_flag():
            async with self.session_factory() as db:
                row = await agent_runtime.get_request_trace(db, "req-api-cancel", 7)
                return row.cancel_requested if row else None

        self.assertTrue(asyncio.run(read_flag()))

    def test_finish_request_persists_result_and_cancelled(self):
        self._insert(
            request_id="req-api-finish", user_id=7, project_id=None,
            conversation_id="wx-api-finish", status="running",
            started_at=datetime.now(), updated_at=datetime.now(),
        )

        async def finish():
            await agent_runtime.finish_request(
                request_id="req-api-finish", user_id=7,
                endpoint="/api/agent/runtime/chat", stage="runtime_chat",
                status="completed",
                result={"kind": "chat", "reply": "done", "cards": [], "actions": []},
                session_factory=self.session_factory,
            )
            async with self.session_factory() as db:
                return await agent_runtime.get_request_trace(db, "req-api-finish", 7)

        row = asyncio.run(finish())
        self.assertEqual(row.status, "completed")
        self.assertIn("done", row.result_json)


if __name__ == "__main__":
    unittest.main()
