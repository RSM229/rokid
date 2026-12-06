"""阶段二 step7b：runtime 流式入口 SSE 协议。"""
from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace

from app.routers import agent as agent_router
from app.services import agent_scope, agent_tools, agent_runtime_v2


class RuntimeStreamEndpointTest(unittest.IsolatedAsyncioTestCase):
    async def test_emits_meta_reasoning_answer_done(self):
        async def fake_scope(db, user, conversation_id):
            return SimpleNamespace(project_id=16)

        async def fake_run(db, **kwargs):
            emit = kwargs.get("emit")
            await emit({"type": "reasoning", "text": "想一想"})
            await emit({"type": "answer", "text": "答复"})
            return {"kind": "chat", "reply": "答复", "cards": [], "actions": []}

        async def fake_save(db, user_id, conversation_id, result, project_id=None):
            return None

        class FakeDb:
            async def get(self, model, key):
                return None

            async def commit(self):
                return None

            async def rollback(self):
                return None

        originals = {
            "scope": agent_scope.resolve_agent_scope,
            "run": agent_runtime_v2.run,
            "save": agent_tools.append_conversation_response,
        }
        agent_scope.resolve_agent_scope = fake_scope
        agent_runtime_v2.run = fake_run
        agent_tools.append_conversation_response = fake_save
        try:
            response = await agent_router.agent_runtime_chat_stream(
                SimpleNamespace(
                    message="你好", conversation_id="c-stream",
                    attachment_ids=[], images=[], mentions=[],
                    material="", prefill=None, form_values={},
                    provider=None, model=None, request_id="r1",
                ),
                user=SimpleNamespace(id=7),
                db=FakeDb(),
            )
            chunks = []
            async for chunk in response.body_iterator:
                chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
        finally:
            agent_scope.resolve_agent_scope = originals["scope"]
            agent_runtime_v2.run = originals["run"]
            agent_tools.append_conversation_response = originals["save"]

        text = "".join(chunks)
        self.assertIn("event: meta", text)
        self.assertIn("event: reasoning", text)
        self.assertIn("event: answer", text)
        self.assertIn("event: done", text)
        self.assertIn('"runtime": "v2"', text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
