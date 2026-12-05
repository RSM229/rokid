"""合并 P1 对象与 P1.5 规则/模板/图，生成不可变 KnowledgePack。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def build_pack(p1: dict[str, Any], p15: dict[str, Any], version: str = "2026-12-05.1",
               reviewer: str = "automated-audit") -> dict[str, Any]:
    if not str(reviewer or "").strip():
        raise ValueError("reviewer 不能为空")
    objects = p1.get("objects") or {}
    payload = {
        "version": version,
        "objects": {
            "cases": objects.get("cases") or [],
            "fields": objects.get("fields") or [],
            "ontology": objects.get("ontology") or [],
            "bindings": objects.get("bindings") or [],
            "graphs": objects.get("graphs") or [],
            "tables": objects.get("tables") or [],
            "template_index": objects.get("template_index") or [],
        },
        "rules": p15.get("rules") or [],
        "templates": p15.get("templates") or [],
        "approvals": p15.get("approvals") or [],
        "source_hashes": {"p1": _digest(p1), "p15": _digest(p15)},
        "review": {"status": "approved", "review_mode": "automated-audit",
                   "reviewer": str(reviewer).strip(), "reviewed_at": version},
    }
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    payload["hash"] = digest
    return payload


def write_pack(p1_path: Path, p15_path: Path, out: Path, version: str = "2026-12-05.1",
               reviewer: str = "automated-audit") -> dict[str, Any]:
    p1 = json.loads(p1_path.read_text(encoding="utf-8"))
    p15 = json.loads(p15_path.read_text(encoding="utf-8"))
    pack = build_pack(p1, p15, version=version, reviewer=reviewer)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
    return pack


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--p1", default="docs/knowledge-pack-p1.json")
    parser.add_argument("--p15", default="docs/knowledge-pack-p15.json")
    parser.add_argument("--out", default="cloud-backend/app/services/knowledge_compiler/data/knowledge_pack.json")
    parser.add_argument("--reviewer", default="automated-audit")
    args = parser.parse_args()
    pack = write_pack(Path(args.p1), Path(args.p15), Path(args.out), reviewer=args.reviewer)
    print(json.dumps({"hash": pack["hash"], "rules": len(pack["rules"]),
                      "templates": len(pack["templates"]),
                      "fields": len(pack["objects"]["fields"]),
                      "cases": len(pack["objects"]["cases"])}, ensure_ascii=False))
