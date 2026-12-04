"""知识编译器的规范化源对象。纯数据，不依赖 DB。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SourceUnit:
    unit_id: str
    doc: str
    kind: str
    locator: dict[str, Any]
    text: str
    hash: str
    duplicate_of: str | None = None


@dataclass
class SourceDocument:
    path: str
    name: str
    doc_type: str
    sha256: str
    units: list[SourceUnit] = field(default_factory=list)


@dataclass
class CoverageRow:
    source: str
    expected: int
    actual: int
    unit: str

    @property
    def ratio(self) -> float:
        return 1.0 if self.expected <= 0 else min(1.0, self.actual / self.expected)
