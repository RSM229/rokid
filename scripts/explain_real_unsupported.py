"""解释 real_unsupported：claim 是否存在于 pack（工具未覆盖）或完全不在 pack。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

PACK = Path("cloud-backend/app/services/knowledge_compiler/data/knowledge_pack.json")
CLASS = Path("docs/claim-downgrade-v3c.json")
OUT = Path("docs/real-unsupported-explained.json")


def main() -> None:
    pack_text = PACK.read_text(encoding="utf-8")
    data = json.loads(CLASS.read_text(encoding="utf-8"))
    details = []
    for case in data["cases"]:
        if case["case_category"] != "real_unsupported":
            continue
        claims = []
        for claim in case["claims"]:
            value = str(claim.get("value") or "")
            if not value:
                continue
            in_pack = value in pack_text
            if claim["type"] in {"date", "time", "quantity"}:
                cause = "generated_value"
            elif in_pack:
                cause = "in_pack_not_retrieved"
            else:
                cause = "not_in_pack"
            claims.append({"type": claim["type"], "value": value, "cause": cause})
        details.append({"case_id": case["case_id"], "layer": case["layer"], "claims": claims})
    causes = Counter(claim["cause"] for item in details for claim in item["claims"])
    OUT.write_text(json.dumps({"summary": dict(causes), "cases": details},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"cases": len(details), "summary": dict(causes)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
