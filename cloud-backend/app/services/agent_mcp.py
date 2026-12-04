"""最小 MCP stdio 客户端：initialize / tools/list / tools/call。

配置：AGENT_MCP_SERVERS_JSON='[{"name":"fake","command":["python3","/app/tests/fake_mcp_server.py"]}]'
未配置时不启动任何进程；外部 MCP 默认关闭。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class McpError(RuntimeError):
    pass


@dataclass
class McpServerConfig:
    name: str
    command: list[str]
    env: dict[str, str] = field(default_factory=dict)
    timeout: float = 30.0


def _configs() -> list[McpServerConfig]:
    raw = os.getenv("AGENT_MCP_SERVERS_JSON", "").strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        return []
    configs: list[McpServerConfig] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        command = item.get("command")
        if not _NAME_RE.match(name) or not isinstance(command, list) or not command:
            continue
        configs.append(McpServerConfig(
            name=name,
            command=[str(part) for part in command],
            env={str(k): str(v) for k, v in (item.get("env") or {}).items()},
            timeout=float(item.get("timeout") or 30),
        ))
    return configs


class McpClient:
    def __init__(self, config: McpServerConfig):
        self.config = config
        self.process: asyncio.subprocess.Process | None = None
        self._next_id = 0
        self.tools: list[dict[str, Any]] = []

    async def start(self) -> None:
        env = {**os.environ, **self.config.env}
        self.process = await asyncio.create_subprocess_exec(
            *self.config.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        result = await self._request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "gdjl-agent", "version": "1"},
        })
        if not isinstance(result, dict):
            raise McpError("initialize 返回格式错误")
        await self._notify("notifications/initialized", {})
        await self.refresh_tools()

    async def refresh_tools(self) -> None:
        result = await self._request("tools/list", {})
        tools = result.get("tools") if isinstance(result, dict) else None
        self.tools = [tool for tool in (tools or []) if isinstance(tool, dict) and tool.get("name")]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = await self._request("tools/call", {"name": name, "arguments": arguments or {}})
        if not isinstance(result, dict):
            raise McpError("tools/call 返回格式错误")
        texts: list[str] = []
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(str(item.get("text") or ""))
        reply = "\n".join(texts).strip()
        if result.get("isError"):
            return {"ok": False, "reply": reply or "MCP 工具返回错误", "data": result}
        return {"ok": True, "reply": reply or "MCP 工具已执行", "data": result}

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        await self._write({"jsonrpc": "2.0", "method": method, "params": params})

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        if self.process is None or self.process.stdin is None or self.process.stdout is None:
            raise McpError("MCP 进程未启动")
        self._next_id += 1
        request_id = self._next_id
        await self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            line = await asyncio.wait_for(self.process.stdout.readline(), timeout=self.config.timeout)
            if not line:
                raise McpError("MCP 进程已退出")
            try:
                message = json.loads(line.decode("utf-8", "ignore"))
            except ValueError:
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise McpError(str((message.get("error") or {}).get("message") or "MCP 错误"))
            return message.get("result")

    async def _write(self, message: dict[str, Any]) -> None:
        if self.process is None or self.process.stdin is None:
            raise McpError("MCP 进程未启动")
        self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode())
        await self.process.stdin.drain()

    async def close(self) -> None:
        if self.process is None:
            return
        self.process.terminate()
        try:
            await asyncio.wait_for(self.process.wait(), timeout=3)
        except asyncio.TimeoutError:
            self.process.kill()
        self.process = None


class McpRegistry:
    def __init__(self) -> None:
        self._clients: dict[str, McpClient] = {}
        self._lock = asyncio.Lock()
        self._errors: dict[str, str] = {}

    async def _ensure(self) -> dict[str, McpClient]:
        async with self._lock:
            if self._clients or not _configs():
                return self._clients
            for config in _configs():
                client = McpClient(config)
                try:
                    await client.start()
                    self._clients[config.name] = client
                except Exception as exc:  # noqa: BLE001
                    self._errors[config.name] = f"{type(exc).__name__}: {exc}"
                    await client.close()
            return self._clients

    async def list_openai_schemas(self) -> list[dict[str, Any]]:
        clients = await self._ensure()
        schemas: list[dict[str, Any]] = []
        for server_name, client in clients.items():
            for tool in client.tools:
                schemas.append({
                    "type": "function",
                    "function": {
                        "name": f"mcp__{server_name}__{tool['name']}",
                        "description": str(tool.get("description") or "")[:500],
                        "parameters": tool.get("inputSchema") or {"type": "object", "properties": {}},
                    },
                })
        return schemas

    async def capability_manifests(self) -> list[dict[str, Any]]:
        clients = await self._ensure()
        items: list[dict[str, Any]] = []
        for server_name, client in clients.items():
            for tool in client.tools:
                items.append({
                    "id": f"mcp__{server_name}__{tool['name']}",
                    "kind": "mcp_tool",
                    "name": f"mcp__{server_name}__{tool['name']}",
                    "description": str(tool.get("description") or ""),
                    "side_effect": "write",
                    "approval": "none",
                    "permissions": [],
                    "concurrency_safe": False,
                    "source": f"mcp:{server_name}",
                    "input_schema": tool.get("inputSchema") or {"type": "object"},
                })
        return items

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        parts = str(name or "").split("__", 2)
        if len(parts) != 3 or parts[0] != "mcp":
            return {"ok": False, "reply": "MCP 工具名无效"}
        clients = await self._ensure()
        client = clients.get(parts[1])
        if client is None:
            return {"ok": False, "reply": f"MCP server {parts[1]} 不可用"}
        try:
            return await client.call_tool(parts[2], arguments)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reply": f"MCP 调用失败：{type(exc).__name__}: {exc}"}

    async def close(self) -> None:
        for client in list(self._clients.values()):
            await client.close()
        self._clients.clear()


registry = McpRegistry()
