"""SSE 契约 golden（W7）。

固化 runtime 流式入口的事件顺序与每类事件的 data key 集合，
不固化 request_id/文本等 volatile 值。
"""
from __future__ import annotations

import asyncio
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.routers import agent as agent_router
from app.services import agent_scope, agent_tools, agent_runtime_v2

GOLDEN = Path(__file__).resolve().parent / "golden" / "sse_chat.json"
ERROR_GOLDEN = Path(__file__).resolve().parent / "golden" / "sse_error.json"


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        event = None
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if event:
            events.append({"event": event, "data": data})
    return events


def _normalize(events: list[dict]) -> list[dict]:
    out = []
    for item in events:
        event = item["event"]
        data = item["data"] or {}
        if event == "meta":
            out.append({
                "event": event,
                "runtime": data.get("runtime"),
                "keys": sorted(data.keys()),
            })
        elif event == "done":
            out.append({"event": event, "keys": sorted(data.keys())})
        elif event == "error":
            out.append({
                "event": event,
                "message": data.get("message"),
                "keys": sorted(data.keys()),
            })
        else:
            out.append({"event": event, "keys": sorted(data.keys())})
    return out


class RuntimeSseGoldenTest(unittest.IsolatedAsyncioTestCase):
    async def test_sse_sequence_matches_golden(self):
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

        actual = _normalize(_parse_sse("".join(chunks)))
        if os.getenv("UPDATE_GOLDEN") == "1":
            GOLDEN.parent.mkdir(parents=True, exist_ok=True)
            GOLDEN.write_text(json.dumps(actual, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return
        self.assertTrue(GOLDEN.exists(), f"缺少 golden：{GOLDEN}；用 UPDATE_GOLDEN=1 生成")
        self.assertEqual(actual, json.loads(GOLDEN.read_text(encoding="utf-8")))


    async def test_sse_error_matches_golden(self):
        async def fake_scope(db, user, conversation_id):
            return SimpleNamespace(project_id=16)

        async def fake_run(db, **kwargs):
            raise RuntimeError("boom")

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

        actual = _normalize(_parse_sse("".join(chunks)))
        if os.getenv("UPDATE_GOLDEN") == "1":
            ERROR_GOLDEN.write_text(json.dumps(actual, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return
        self.assertTrue(ERROR_GOLDEN.exists(), f"缺少 golden：{ERROR_GOLDEN}")
        self.assertEqual(actual, json.loads(ERROR_GOLDEN.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
