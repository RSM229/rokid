"""MCP stdio 客户端测试：动态 tools/list + tools/call。"""
import json
import os
import unittest

from app.services.agent_mcp import McpRegistry


class McpClientTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        os.environ["AGENT_MCP_SERVERS_JSON"] = json.dumps([{
            "name": "fake",
            "command": ["python3", "/app/tests/fake_mcp_server.py"],
            "timeout": 10,
        }])
        self.registry = McpRegistry()

    async def asyncTearDown(self):
        await self.registry.close()
        os.environ.pop("AGENT_MCP_SERVERS_JSON", None)

    async def test_list_and_call(self):
        schemas = await self.registry.list_openai_schemas()
        names = [item["function"]["name"] for item in schemas]
        self.assertIn("mcp__fake__echo", names)
        result = await self.registry.call("mcp__fake__echo", {"text": "hello"})
        self.assertTrue(result.get("ok"))
        self.assertIn("echo:hello", result.get("reply"))

    async def test_capability_manifest(self):
        items = await self.registry.capability_manifests()
        self.assertTrue(any(item["id"] == "mcp__fake__echo" and item["kind"] == "mcp_tool" for item in items))

    async def test_call_after_process_close_is_isolated(self):
        await self.registry.list_openai_schemas()
        for client in self.registry._clients.values():
            await client.close()
        result = await self.registry.call("mcp__fake__echo", {"text": "x"})
        self.assertFalse(result.get("ok"))
        self.assertIn("MCP 调用失败", result.get("reply") or "")


if __name__ == "__main__":
    unittest.main()
