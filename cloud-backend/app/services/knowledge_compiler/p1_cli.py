"""P1 CLI：抽取 Case/Field/Ontology/Binding/Graph/RuleCandidate 并校验 locator。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from app.services.knowledge_compiler.extractors import extract_all


def _doc_lines(doc: str, desktop: Path) -> int:
    path = desktop / doc
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8", errors="ignore").splitlines())


def validate(objects: dict[str, Any], desktop: Path) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for group in ("cases", "fields", "ontology", "bindings", "rules"):
        for item in objects.get(group, []):
            if item.get("source") == "system_spec":
                continue
            locator = item.get("source_locator") or {}
            doc = locator.get("doc")
            if not doc:
                issues.append({"object": item, "issue": "missing_doc"})
                continue
            path = desktop / doc
            if not path.exists():
                issues.append({"object": item, "issue": "doc_not_found", "doc": doc})
                continue
            if "line" in locator and locator["line"] > _doc_lines(doc, desktop):
                issues.append({"object": item, "issue": "line_out_of_range", "doc": doc})
    for graph in objects.get("graphs", []):
        if not graph.get("source_locator", {}).get("doc"):
            issues.append({"object": graph.get("graph_id"), "issue": "graph_missing_doc"})
    return issues


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--desktop", default=r"C:\Users\NJHTR\Desktop")
    parser.add_argument("--out", default="docs/knowledge-pack-p1.json")
    args = parser.parse_args()
    desktop = Path(args.desktop)
    md = list(desktop.glob("*.md"))
    xlsx = list(desktop.glob("*.xlsx"))
    svg = [path for path in desktop.glob("*.html") if "<svg" in path.read_text(encoding="utf-8", errors="ignore").lower()]
    objects = extract_all(md, xlsx, svg)
    issues = validate(objects, desktop)
    report = {
        "counts": {
            "cases": len(objects["cases"]),
            "fields": len(objects["fields"]),
            "ontology": len(objects["ontology"]),
            "bindings": sum(1 for item in objects["bindings"] if item.get("kind") == "binding"),
            "template_examples": sum(1 for item in objects["bindings"] if item.get("kind") == "template_example"),
            "rules": len(objects["rules"]),
            "rule_numbered": sum(1 for item in objects["rules"] if item.get("row_kind") == "numbered"),
            "rule_table_rows": sum(1 for item in objects["rules"] if item.get("row_kind") == "table_row"),
            "graphs": len(objects["graphs"]),
            "tables": len(objects.get("tables") or []),
            "table_rows": sum(len(table.get("rows") or []) for table in (objects.get("tables") or [])),
            "template_index": len(objects.get("template_index") or []),
        },
        "graphs": [
            {"graph_id": graph["graph_id"], "nodes": len(graph["nodes"]), "edges": len(graph["edges"])}
            for graph in objects["graphs"]
        ],
        "issues": issues,
        "objects": objects,
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report["counts"][k] for k in report["counts"]}, ensure_ascii=False))
    print("graph_nodes", sum(item["nodes"] for item in report["graphs"]), "graph_edges", sum(item["edges"] for item in report["graphs"]))
    print("issues", len(issues))


if __name__ == "__main__":
    main()
