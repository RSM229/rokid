"""ValueType 覆盖报告：typed/unknown、各 base 分布、unknown 清单。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from app.services.knowledge_compiler import runtime
from app.services.knowledge_compiler.value_types import normalize_fields


def main() -> None:
    pack = runtime.load_pack()
    fields = normalize_fields(pack.get("objects", {}).get("fields", []))
    bases = Counter(field["value_type"]["base"] for field in fields)
    unknown = [
        {"field_id": field["field_id"], "record_type": field["record_type"],
         "label": field["label"], "reason": field["value_type"]["unknown_reason"]}
        for field in fields if field["value_type"]["base"] == "unknown"
    ]
    report = {
        "total": len(fields),
        "typed": len(fields) - len(unknown),
        "typed_ratio": round((len(fields) - len(unknown)) / len(fields), 4) if fields else 0,
        "unknown": len(unknown),
        "bases": dict(bases),
        "unknown_fields": unknown,
    }
    Path("docs/value-type-report-v1.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("total", "typed", "typed_ratio", "unknown", "bases")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
