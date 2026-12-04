"""Turn 级证据账本：工具结果 → evidence id → 最终回答引用校验。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_FILENAME = re.compile(r"[\w\u4e00-\u9fa5.-]+\.(?:md|xlsx|docx|pdf|html|txt)", re.I)


@dataclass
class EvidenceItem:
    evidence_id: str
    kind: str
    source_name: str
    source_id: str
    chunk_id: Any = None
    locator: dict[str, Any] = field(default_factory=dict)


class EvidenceLedger:
    def __init__(self) -> None:
        self._items: list[EvidenceItem] = []
        self._seen: set[tuple] = set()

    def add_result(self, tool: str, result: dict[str, Any]) -> None:
        for citation in result.get("citations") or []:
            if not isinstance(citation, dict):
                continue
            source_name = str(citation.get("source_name") or citation.get("source_id") or "").strip()
            source_id = str(citation.get("source_id") or "").strip()
            key = (tool, citation.get("kind"), source_name, source_id, citation.get("chunk_id"))
            if key in self._seen:
                continue
            self._seen.add(key)
            self._items.append(EvidenceItem(
                evidence_id=f"ev_{len(self._items) + 1}",
                kind=str(citation.get("kind") or "knowledge"),
                source_name=source_name,
                source_id=source_id,
                chunk_id=citation.get("chunk_id"),
                locator=citation.get("locator") or {},
            ))

    @property
    def items(self) -> list[dict[str, Any]]:
        return [
            {"evidence_id": item.evidence_id, "kind": item.kind,
             "source_name": item.source_name, "source_id": item.source_id,
             "chunk_id": item.chunk_id, "locator": item.locator}
            for item in self._items
        ]

    def names(self) -> set[str]:
        return {item.source_name for item in self._items if item.source_name}


def verify_citation(reply: str, ledger: EvidenceLedger) -> dict[str, Any]:
    text = str(reply or "")
    items = ledger.items
    if not items:
        return {"status": "no_retrieval", "mentioned": [], "unknown": []}
    names = ledger.names()
    mentioned = sorted(name for name in names if name and name in text)
    unknown = sorted({
        name for name in _FILENAME.findall(text)
        if not any(name == known or name.endswith(known) or known.endswith(name)
                   for known in names)
    })
    if unknown:
        status = "unknown_source"
    elif mentioned:
        status = "verified"
    else:
        status = "unverified"
    return {"status": status, "mentioned": mentioned, "unknown": unknown}
