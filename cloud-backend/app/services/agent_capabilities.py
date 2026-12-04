"""统一能力注册表：ToolSpec + Skills 的模型可见/权限元数据。

MCP 工具在 agent_mcp 中动态发现后也映射为同样的 manifest。
"""
from __future__ import annotations

from typing import Any

from app.services import agent_skills, agent_tools


def _tool_manifest(spec: agent_tools.ToolSpec) -> dict[str, Any]:
    return {
        "id": spec.name,
        "kind": "tool",
        "name": spec.name,
        "description": spec.desc,
        "side_effect": spec.risk,
        "approval": "proposal" if spec.name.startswith("proposal_") else "none",
        "permissions": [spec.permission] if spec.permission else [],
        "concurrency_safe": bool(spec.concurrency_safe),
        "source": "local",
        "input_schema": spec.input_schema or {"type": "object", "properties": {}},
    }


def list_capabilities(user: Any | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for spec in agent_tools.TOOLS:
        if spec.permission and user is not None and not user.has_permission(spec.permission):
            continue
        items.append(_tool_manifest(spec))
    for skill in agent_skills.list_skills():
        items.append({
            "id": f"skill:{skill['name']}",
            "kind": "skill",
            "name": skill["name"],
            "description": skill["description"],
            "when_to_use": skill["when_to_use"],
            "side_effect": "read",
            "approval": "none",
            "permissions": [],
            "concurrency_safe": True,
            "source": "skill",
            "input_schema": {"type": "object", "properties": {}},
        })
    return items


def skills_for_prompt() -> str:
    return agent_skills.catalog_for_prompt()
