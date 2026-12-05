"""知识包量化审计：覆盖率、locator、重复、冲突、图边。

输出 JSON；不修改知识包。
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from app.services.knowledge_compiler import rules as rule_mod
from app.services.knowledge_compiler import templates as template_mod

EXPECTED = {
    "cases": 19,
    "fields": 141,
    "ontology": 8,
    "bindings": 41,
    "graph_nodes": 41,
    "graph_edges": 28,
    "tables": 7,
    "table_rows": 874,
    "approvals": 11,
    "template_index": 1,
}


def audit(pack: dict, p1: dict, p15: dict | None = None) -> dict:
    objects = pack.get("objects") or {}
    cases = objects.get("cases") or []
    fields = objects.get("fields") or []
    ontology = objects.get("ontology") or []
    bindings = objects.get("bindings") or []
    graphs = objects.get("graphs") or []
    tables = objects.get("tables") or []
    rules = pack.get("rules") or []
    templates = pack.get("templates") or []
    approvals = pack.get("approvals") or []
    template_index = objects.get("template_index") or []

    locator_missing = []
    for kind, items in (("case", cases), ("field", fields), ("ontology", ontology),
                        ("binding", bindings), ("rule", rules), ("template", templates),
                        ("table", tables)):
        for item in items:
            if not isinstance(item.get("source_locator"), dict) or not item["source_locator"].get("doc"):
                locator_missing.append({"kind": kind, "id": item.get("case_id") or item.get("field_id")
                                        or item.get("rule_id") or item.get("template_id") or item.get("code")})

    duplicate_ids = []
    for kind, key in (("case", "case_id"), ("field", "field_id"), ("rule", "rule_id"), ("template", "template_id")):
        items = {"case": cases, "field": fields, "rule": rules, "template": templates}[kind]
        counts = Counter(str(item.get(key)) for item in items if item.get(key))
        duplicate_ids.extend({"kind": kind, "id": value, "count": count}
                             for value, count in counts.items() if count > 1)

    rule_conflicts = rule_mod.conflicts(rules)
    template_conflicts = template_mod.compile_templates(bindings)["conflicts"]
    graph_nodes = sum(len(graph.get("nodes") or []) for graph in graphs)
    graph_edges = sum(len(graph.get("edges") or []) for graph in graphs)
    semantic_edges = sum(
        1 for graph in graphs for edge in (graph.get("edges") or [])
        if edge.get("source") and edge.get("target")
    )

    counts = {"cases": len(cases), "fields": len(fields), "ontology": len(ontology),
              "bindings": sum(1 for item in bindings if item.get("kind") == "binding"),
              "template_examples": sum(1 for item in bindings if item.get("kind") == "template_example"),
              "rules": len(rules), "templates": len(templates),
              "graph_nodes": graph_nodes, "graph_edges": graph_edges,
              "graph_edges_semantic": semantic_edges,
              "tables": len(tables),
              "table_rows": sum(len(table.get("rows") or []) for table in tables),
              "approvals": len(approvals),
              "template_index": len(template_index)}
    coverage = {
        key: {"expected": expected, "actual": counts[key],
              "ratio": round(min(1.0, counts[key] / expected) if expected else 1.0, 4)}
        for key, expected in EXPECTED.items()
    }
    passed = (not locator_missing and not duplicate_ids and not rule_conflicts
              and not template_conflicts and all(item["ratio"] >= 0.95 for item in coverage.values()))
    import hashlib
    payload = dict(pack)
    payload.pop("hash", None)
    self_hash = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    hash_match = self_hash == pack.get("hash")
    review = pack.get("review") or {}
    review_ok = (review.get("status") == "approved"
                 and bool(str(review.get("reviewer") or "").strip()))
    passed = passed and hash_match and review_ok
    source_match = True
    if p15 is not None:
        digest = lambda value: hashlib.sha256(
            json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        expected = pack.get("source_hashes") or {}
        source_match = (expected.get("p1") == digest(p1)
                        and expected.get("p15") == digest(p15))
        passed = passed and source_match
    return {
        "pack_hash": pack.get("hash"),
        "self_hash": self_hash,
        "hash_match": hash_match,
        "review": review,
        "review_ok": review_ok,
        "source_hashes": pack.get("source_hashes"),
        "source_match": source_match,
        "counts": counts,
        "coverage": coverage,
        "locator_missing": locator_missing,
        "duplicate_ids": duplicate_ids,
        "rule_conflicts": rule_conflicts,
        "template_conflicts": template_conflicts,
        "status": "pass" if passed else "fail",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pack", default="cloud-backend/app/services/knowledge_compiler/data/knowledge_pack.json")
    parser.add_argument("--p1", default="docs/knowledge-pack-p1.json")
    parser.add_argument("--p15", default="docs/knowledge-pack-p15.json")
    parser.add_argument("--out", default="docs/knowledge-pack-audit.json")
    args = parser.parse_args()
    pack = json.loads(Path(args.pack).read_text(encoding="utf-8"))
    p1 = json.loads(Path(args.p1).read_text(encoding="utf-8"))
    p15 = json.loads(Path(args.p15).read_text(encoding="utf-8"))
    report = audit(pack, p1, p15)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": report["status"], "counts": report["counts"],
                      "locator_missing": len(report["locator_missing"]),
                      "duplicate_ids": len(report["duplicate_ids"]),
                      "rule_conflicts": len(report["rule_conflicts"]),
                      "template_conflicts": len(report["template_conflicts"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
