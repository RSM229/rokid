"""阶段二 step5：流式 tool_call delta 归一、重复 name 去重、结束兜底 flush。"""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from app.services import model_gateway


def _line(payload: dict) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False)


class FakeResponse:
    status_code = 200

    def __init__(self, lines: list[str]):
        self.lines = lines

    async def aread(self) -> bytes:
        return b""

    async def aiter_lines(self):
        for line in self.lines:
            yield line


class FakeStream:
    def __init__(self, lines: list[str]):
        self.lines = lines

    async def __aenter__(self):
        return FakeResponse(self.lines)

    async def __aexit__(self, *args):
        return False


class FakeClient:
    def __init__(self, lines: list[str]):
        self.lines = lines

    def stream(self, *args, **kwargs):
        return FakeStream(self.lines)


class StreamToolCallTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._orig_config = model_gateway.get_runtime_model_config
        self._orig_require = model_gateway._require_available

        async def fake_config(_name: str):
            return SimpleNamespace(
                base_url="http://fake.local", model_id="fake", api_key="k",
                enabled=True, config_type="llm", model_type="llm",
            )

        model_gateway.get_runtime_model_config = fake_config
        model_gateway._require_available = lambda config: None

    async def asyncTearDown(self):
        model_gateway.get_runtime_model_config = self._orig_config
        model_gateway._require_available = self._orig_require

    async def _collect(self, lines: list[str]) -> list[dict]:
        events: list[dict] = []
        async for event in model_gateway.stream_chat_completion(
            [{"role": "user", "content": "hi"}], client=FakeClient(lines),
        ):
            events.append(event)
        return events

    async def test_fragments_merge_without_duplicating_name(self):
        lines = [
            _line({"choices": [{"delta": {"tool_calls": [{
                "index": 0, "id": "call_1",
                "function": {"name": "final", "arguments": '{"te'},
            }]}, "finish_reason": None}]}),
            _line({"choices": [{"delta": {"tool_calls": [{
                "index": 0,
                "function": {"name": "final", "arguments": 'xt":"hi"}'},
            }]}, "finish_reason": None}]}),
            _line({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
            "data: [DONE]",
        ]
        events = await self._collect(lines)
        calls = [event for event in events if event["type"] == "tool_calls"]
        self.assertEqual(len(calls), 1)
        merged = calls[0]["tool_calls"]
        self.assertEqual(merged[0]["id"], "call_1")
        self.assertEqual(merged[0]["function"]["name"], "final")
        self.assertEqual(merged[0]["function"]["arguments"], '{"text":"hi"}')

    async def test_flush_on_stream_end_without_finish_reason(self):
        lines = [
            _line({"choices": [{"delta": {"tool_calls": [{
                "index": 0, "id": "call_2",
                "function": {"name": "ask_user", "arguments": '{"question":"x"}'},
            }]}, "finish_reason": None}]}),
            _line({"choices": [{"delta": {}, "finish_reason": "stop"}]}),
            "data: [DONE]",
        ]
        events = await self._collect(lines)
        calls = [event for event in events if event["type"] == "tool_calls"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["tool_calls"][0]["function"]["name"], "ask_user")

    async def test_tool_calls_are_sorted_by_index(self):
        fragments = {}
        model_gateway._merge_tool_call_piece(fragments, {
            "index": 1, "id": "b", "function": {"name": "second", "arguments": "{}"},
        })
        model_gateway._merge_tool_call_piece(fragments, {
            "index": 0, "id": "a", "function": {"name": "first", "arguments": "{}"},
        })
        merged = model_gateway._flush_tool_calls(fragments)
        self.assertEqual([call["id"] for call in merged], ["a", "b"])
        self.assertEqual(fragments, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
