"""从流程图中编译 Approval 对象：审批要求、签认链、归档动作。"""
from __future__ import annotations

from typing import Any


def _kind(label: str) -> str | None:
    if "→" in label and ("签认" in label or "复核" in label):
        return "signoff_chain"
    if "需审批" in label or "审批流转" in label:
        return "approval_required"
    if "审批分流" in label:
        return "approval_route"
    if "是否需审批" in label:
        return "approval_decision"
    if "归档" in label:
        return "archive"
    return None


def compile_approvals(graphs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    approvals: list[dict[str, Any]] = []
    for graph in graphs:
        for node in graph.get("nodes") or []:
            label = str(node.get("label") or "").strip()
            kind = _kind(label)
            if not kind:
                continue
            steps = [part.strip() for part in label.split("→") if part.strip()] if "→" in label else []
            approvals.append({
                "approval_id": f"approval.{graph.get('graph_id')}.{node.get('id')}",
                "kind": kind,
                "label": label,
                "steps": steps,
                "graph_id": graph.get("graph_id"),
                "node_id": node.get("id"),
                "source_locator": {
                    **(graph.get("source_locator") or {}),
                    "graph_id": graph.get("graph_id"),
                    "node_id": node.get("id"),
                },
            })
    return approvals
