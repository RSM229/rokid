"""构建源对象清单：去重、计数、覆盖率。"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from app.services.knowledge_compiler.models import CoverageRow, SourceDocument, SourceUnit
from app.services.knowledge_compiler.parsers import parse_document


def dedupe(docs: Iterable[SourceDocument]) -> list[SourceUnit]:
    seen: dict[str, str] = {}
    duplicates: list[SourceUnit] = []
    for doc in docs:
        for unit in doc.units:
            if not unit.text.strip():
                continue
            previous = seen.get(unit.hash)
            if previous:
                duplicates.append(SourceUnit(
                    unit_id=unit.unit_id, doc=unit.doc, kind=unit.kind,
                    locator=unit.locator, text=unit.text, hash=unit.hash,
                    duplicate_of=previous,
                ))
            else:
                seen[unit.hash] = unit.unit_id
    return duplicates


def build_inventory(paths: Iterable[Path]) -> dict[str, Any]:
    docs = [parse_document(path) for path in paths]
    duplicates = dedupe(docs)
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for doc in docs:
        for unit in doc.units:
            counts[doc.name][unit.kind] += 1
    return {
        "documents": [
            {"name": doc.name, "type": doc.doc_type, "sha256": doc.sha256,
             "units": len(doc.units), "counts": dict(counts[doc.name])}
            for doc in docs
        ],
        "duplicates": [
            {"unit_id": item.unit_id, "doc": item.doc, "kind": item.kind,
             "duplicate_of": item.duplicate_of}
            for item in duplicates
        ],
        "totals": {
            "documents": len(docs),
            "units": sum(len(doc.units) for doc in docs),
            "duplicates": len(duplicates),
        },
    }


def coverage(inventory: dict[str, Any], spec: dict[str, dict[str, int]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_doc = {item["name"]: item for item in inventory.get("documents", [])}
    for doc_name, expected in spec.items():
        item = by_doc.get(doc_name)
        actual_counts = item["counts"] if item else {}
        for kind, expected_count in expected.items():
            actual = int(actual_counts.get(kind, 0))
            row = CoverageRow(source=doc_name, expected=int(expected_count), actual=actual, unit=kind)
            rows.append({
                "source": doc_name, "unit": kind,
                "expected": row.expected, "actual": row.actual,
                "ratio": round(row.ratio, 4),
            })
    return rows


def load_spec(path: Path) -> dict[str, dict[str, int]]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_report(paths: Iterable[Path], out: Path, spec_path: Path | None = None) -> dict[str, Any]:
    inventory = build_inventory(paths)
    if spec_path and spec_path.exists():
        inventory["coverage"] = coverage(inventory, load_spec(spec_path))
        inventory["coverage_min"] = round(
            min((row["ratio"] for row in inventory["coverage"]), default=1.0), 4,
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8")
    return inventory
