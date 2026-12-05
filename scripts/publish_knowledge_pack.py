"""发布知识包：审计 PASS 才写入生产 data 目录，并落审计报告。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from knowledge_pack_audit import audit  # noqa: E402
from app.services.knowledge_compiler.pack import build_pack  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--p1", default="docs/knowledge-pack-p1.json")
    parser.add_argument("--p15", default="docs/knowledge-pack-p15.json")
    parser.add_argument("--data", default="cloud-backend/app/services/knowledge_compiler/data/knowledge_pack.json")
    parser.add_argument("--audit", default="docs/knowledge-pack-audit.json")
    parser.add_argument("--version", default="2026-12-05.1")
    args = parser.parse_args()
    p1 = json.loads(Path(args.p1).read_text(encoding="utf-8"))
    p15 = json.loads(Path(args.p15).read_text(encoding="utf-8"))
    pack = build_pack(p1, p15, version=args.version)
    report = audit(pack, p1, p15)
    Path(args.audit).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if report["status"] != "pass":
        print(json.dumps({"status": "rejected", "audit": report["status"]}, ensure_ascii=False))
        return 1
    Path(args.data).parent.mkdir(parents=True, exist_ok=True)
    Path(args.data).write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "published", "hash": pack["hash"], "version": pack["version"],
                      "review": pack["review"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
