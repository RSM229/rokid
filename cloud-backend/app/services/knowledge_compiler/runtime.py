"""知识包运行时：模板选择、规则求值、草稿校验。

纯函数；不依赖 DB / Agent。工具层只做参数与格式化。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.services.knowledge_compiler.rules import resolve_routing, select_template, validate_text

PACK_PATH = Path(__file__).parent / "data" / "knowledge_pack.json"

_ALIASES = {
    "旁站": "旁站记录",
    "巡视": "日常巡视记录",
    "日常巡视": "日常巡视记录",
    "危大巡视": "危大巡视",
    "监理日志": "监理日志",
    "安全监理日志": "安全监理日志",
}


@lru_cache(maxsize=4)
def load_pack(path: str | None = None) -> dict[str, Any]:
    target = Path(path) if path else PACK_PATH
    if not target.exists():
        return {"objects": {}, "rules": [], "templates": [], "hash": ""}
    return json.loads(target.read_text(encoding="utf-8"))


def canonical_record_type(value: str) -> str:
    text = str(value or "").strip()
    return _ALIASES.get(text, text)


def _citations(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"kind": "knowledge", "source_name": item.get("doc"), "source_id": item.get("doc"),
         "locator": item}
        for item in items if item
    ]


def template_get(record_type: str, project_type: str = "市政", pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    record = canonical_record_type(record_type)
    facts = {"record_type": record, "project_type": project_type}
    rules = [rule for rule in pack.get("rules", []) if rule.get("kind") == "template_select"]
    matched = select_template(facts, rules)
    if not matched:
        return {"ok": False, "reply": f"没有找到 {project_type} / {record} 的选表规则。",
                "data": {"record_type": record, "project_type": project_type}, "citations": []}
    form_no = matched[0]["then"].get("form_no")
    template = next((item for item in pack.get("templates", []) if item.get("form_no") == form_no), None)
    if not template:
        return {"ok": False, "reply": f"规则指向 {form_no}，但知识包里没有该模板。",
                "data": {"form_no": form_no}, "citations": _citations([matched[0].get("source_locator")])}
    fields = [field for field in pack.get("objects", {}).get("fields", [])
              if field.get("record_type") == record]
    required = [field["label"] for field in fields if field.get("required")]
    return {
        "ok": True,
        "reply": f"{record}（{project_type}）使用 {form_no}，共 {template.get('binding_count')} 个填格、{len(required)} 个必填字段。",
        "data": {"record_type": record, "project_type": project_type, "form_no": form_no,
                 "template": template, "fields": fields, "required_fields": required},
        "citations": _citations([matched[0].get("source_locator")]),
    }


def rule_eval(facts: dict[str, Any], pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    normalized = dict(facts)
    normalized["record_type"] = canonical_record_type(str(facts.get("record_type") or ""))
    rules = pack.get("rules", [])
    generation = [rule for rule in rules if rule.get("kind") == "generation"
                  and rule.get("when", {}).get("record_type") == normalized["record_type"]]
    templates = select_template(normalized, [rule for rule in rules if rule.get("kind") == "template_select"])
    routing = resolve_routing(str(facts.get("process") or ""), rules)
    return {
        "ok": True,
        "reply": f"命中 {len(generation)} 条生成规则、{len(templates)} 条选表规则、{len(routing)} 条分类路由。",
        "data": {"generation": generation, "template": templates, "routing": routing},
        "citations": _citations([
            *(rule.get("source_locator") for rule in generation),
            *(rule.get("source_locator") for rule in templates),
        ]),
    }


def validate_draft(record_type: str, fields: dict[str, Any], text: str = "",
                   project_type: str = "市政", pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    record = canonical_record_type(record_type)
    all_fields = pack.get("objects", {}).get("fields", [])
    required = [field for field in all_fields
                if field.get("record_type") == record and field.get("required")]
    provided = {str(key).strip() for key, value in (fields or {}).items() if str(value).strip()}
    missing = [field["label"] for field in required if field["label"] not in provided]
    template = template_get(record, project_type, pack)
    text_issues = validate_text(text, {"record_type": record, "project_type": project_type},
                                pack.get("rules", []))
    ok = template.get("ok") and not missing and not text_issues
    return {
        "ok": ok,
        "reply": ("草稿校验通过。" if ok else
                  f"缺 {len(missing)} 个必填字段、{len(text_issues)} 条内容问题。"),
        "data": {
            "record_type": record, "missing_fields": missing,
            "content_issues": text_issues, "template": template.get("data"),
            "required_count": len(required),
        },
        "citations": _citations([field.get("source_locator") for field in required][:10]),
    }
