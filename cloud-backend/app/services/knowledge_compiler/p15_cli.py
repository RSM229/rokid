"""P1.5 CLI：规则 DSL、Template 聚合、图边语义化报告。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.services.knowledge_compiler.approvals import compile_approvals
from app.services.knowledge_compiler.rules import compile_rules, conflicts
from app.services.knowledge_compiler.templates import compile_templates


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--p1", default="docs/knowledge-pack-p1.json")
    parser.add_argument("--out", default="docs/knowledge-pack-p15.json")
    args = parser.parse_args()
    p1 = json.loads(Path(args.p1).read_text(encoding="utf-8"))
    rules = compile_rules(p1["objects"]["rules"])
    template_pack = compile_templates(p1["objects"]["bindings"])
    edges = [
        edge for graph in p1["objects"]["graphs"] for edge in graph["edges"]
    ]
    semantic_edges = sum(1 for edge in edges if edge.get("source") and edge.get("target"))
    report = {
        "rules": rules,
        "rule_counts": {},
        "templates": template_pack["templates"],
        "template_conflicts": template_pack["conflicts"],
        "rule_conflicts": conflicts(rules),
        "graphs": p1["objects"]["graphs"],
        "approvals": compile_approvals(p1["objects"]["graphs"]),
        "graph_edges_semantic": semantic_edges,
        "graph_edges_total": len(edges),
    }
    for rule in rules:
        report["rule_counts"][rule["kind"]] = report["rule_counts"].get(rule["kind"], 0) + 1
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "rules": len(rules),
        "rule_counts": report["rule_counts"],
        "templates": len(report["templates"]),
        "approvals": len(report["approvals"]),
        "template_conflicts": len(report["template_conflicts"]),
        "rule_conflicts": len(report["rule_conflicts"]),
        "graph_edges_semantic": semantic_edges,
        "graph_edges_total": len(edges),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
