"""v3 设计基线审计：逐项重算 pack/runtime 指标，与设计基线 JSON 比对。

在容器或装有 sqlalchemy 的解释器运行：
  PYTHONPATH=/app python /app/design_baseline_audit.py
退出码 0 表示全部一致，1 表示存在漂移。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from app.services import agent_runtime_v2, agent_tools
from app.services.knowledge_compiler import runtime

BASELINE = Path("/app/design-baseline-v3.json")
if not BASELINE.exists():
    BASELINE = Path("docs/design-baseline-v3.json")


def main() -> int:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    pack_path = Path("cloud-backend/app/services/knowledge_compiler/data/knowledge_pack.json")
    if not pack_path.exists():
        pack_path = Path("/app/app/services/knowledge_compiler/data/knowledge_pack.json")
    raw = pack_path.read_text(encoding="utf-8")
    pack = json.loads(raw)
    checks: list[tuple[str, object, object]] = []

    def check(name: str, actual: object, expected: object) -> None:
        checks.append((name, actual, expected))

    check("pack.bytes", pack_path.stat().st_size, baseline["pack"]["bytes"])
    check("pack.chars", len(raw), baseline["pack"]["chars"])
    check("pack.hash", pack.get("hash"), baseline["pack"]["hash"])
    for key, value in baseline["pack"]["objects"].items():
        check(f"pack.objects.{key}", len(pack["objects"].get(key) or []), value)
    check("pack.rules", len(pack.get("rules") or []), baseline["pack"]["rules"])
    check("pack.templates", len(pack.get("templates") or []), baseline["pack"]["templates"])
    check("pack.approvals", len(pack.get("approvals") or []), baseline["pack"]["approvals"])
    check("pack.approval_with_applies_to",
          sum(1 for a in pack.get("approvals") or [] if a.get("applies_to")),
          baseline["pack"]["approval_with_applies_to"])
    check("pack.table_rows", sum(len(t.get("rows") or []) for t in pack["objects"].get("tables") or []),
          baseline["pack"]["table_rows"])
    check("pack.approval_kinds", dict(Counter(a.get("kind") for a in pack.get("approvals") or [])),
          baseline["pack"]["approval_kinds"])
    check("pack.rules_kinds", dict(Counter(r.get("kind") for r in pack.get("rules") or [])),
          baseline["pack"]["rules_kinds"])

    fields = pack["objects"].get("fields") or []
    check("fields.total", len(fields), baseline["fields"]["total"])
    check("fields.required", sum(1 for f in fields if f.get("required")), baseline["fields"]["required"])
    check("fields.system_generated", sum(1 for f in fields if f.get("system_generated")),
          baseline["fields"]["system_generated"])
    check("fields.distinct_type_hint", len({str(f.get("type_hint") or "") for f in fields}),
          baseline["fields"]["distinct_type_hint"])
    check("fields.pangzhan_required",
          sum(1 for f in fields if f.get("record_type") == "旁站记录" and f.get("required")),
          baseline["fields"]["pangzhan_required"])
    hints = [str(f.get("type_hint") or "") for f in fields]
    check("fields.blank_type_hint_fields", sum(1 for h in hints if not h),
          baseline["fields"]["blank_type_hint_fields"])
    check("fields.ask_type_hint_fields", sum(1 for h in hints if h == "ask"),
          baseline["fields"]["ask_type_hint_fields"])
    check("fields.auto_type_hint_fields", sum(1 for h in hints if h == "auto"),
          baseline["fields"]["auto_type_hint_fields"])
    check("fields.enum_variants", len({h for h in hints if h.startswith("枚举")}),
          baseline["fields"]["enum_variants"])
    check("fields.text_type_hint_fields", sum(1 for h in hints if h == "文本"),
          baseline["fields"]["text_type_hint_fields"])
    check("fields.signature_type_hint_fields", sum(1 for h in hints if h == "文本（签章控件）"),
          baseline["fields"]["signature_type_hint_fields"])
    check("fields.date_type_hint_fields", sum(1 for h in hints if h == "日期"),
          baseline["fields"]["date_type_hint_fields"])
    check("fields.datetime_type_hint_fields", sum(1 for h in hints if h == "日期时间"),
          baseline["fields"]["datetime_type_hint_fields"])
    check("fields.number_type_hint_fields", sum(1 for h in hints if h == "数字"),
          baseline["fields"]["number_type_hint_fields"])

    prompt = agent_runtime_v2._system_prompt()
    check("runtime.prompt_chars", len(prompt), baseline["runtime"]["prompt_chars"])
    check("runtime.tools", len(agent_tools.TOOLS), baseline["runtime"]["tools"])
    schemas = [{"name": s.name, "description": s.desc, "parameters": s.params} for s in agent_tools.TOOLS]
    check("runtime.schema_chars", len(json.dumps(schemas, ensure_ascii=False)),
          baseline["runtime"]["schema_chars"])
    knowledge_names = {
        "knowledge_query", "record_resolve", "rule_eval", "template_get", "case_match",
        "process_path", "validate_draft", "text_search", "read_source", "table_query", "approval_get",
    }
    check("runtime.knowledge_tools",
          len([s for s in agent_tools.TOOLS if s.name in knowledge_names]),
          baseline["runtime"]["knowledge_tools"])

    def size(value: object) -> int:
        return len(json.dumps(value, ensure_ascii=False))

    outputs = {
        "template_get_pangzhan": size(runtime.template_get("旁站")),
        "knowledge_query_cases": size(runtime.knowledge_query("cases", {}, 100)),
        "knowledge_query_fields": size(runtime.knowledge_query("fields", {}, 100)),
        "table_query_100": size(runtime.table_query("", "字段清单", 100)),
        "case_match_concrete": size(runtime.case_match("混凝土施工")),
        "approval_get_all": size(runtime.approval_get()),
    }
    for key, value in baseline["tool_output_chars"].items():
        check(f"tool_output.{key}", outputs[key], value)

    wrong_fields = {
        f["label"]: "任意字符串"
        for f in fields
        if f.get("record_type") == "旁站记录" and f.get("required")
    }
    wrong = runtime.validate_draft("旁站记录", wrong_fields, "2026-12-04 旁站")
    check("validation.wrong_values_ok", wrong["ok"], baseline["validation"]["wrong_values_ok"])

    failures = [(name, actual, expected) for name, actual, expected in checks if actual != expected]
    report = {
        "status": "pass" if not failures else "fail",
        "checked": len(checks),
        "failures": [{"name": n, "actual": a, "expected": e} for n, a, e in failures],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
