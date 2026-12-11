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
    "见证": "见证记录",
    "验收": "验收记录",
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
    locators = [matched[0].get("source_locator")]
    locators.extend(binding.get("source_locator") for binding in template.get("bindings", []))
    unique = []
    seen = set()
    for locator in locators:
        key = json.dumps(locator, ensure_ascii=False, sort_keys=True) if locator else ""
        if locator and key not in seen:
            seen.add(key)
            unique.append(locator)
    return {
        "ok": True,
        "reply": f"{record}（{project_type}）使用 {form_no}，共 {template.get('binding_count')} 个填格、{len(required)} 个必填字段。",
        "data": {"record_type": record, "project_type": project_type, "form_no": form_no,
                 "template": template, "fields": fields, "required_fields": required},
        "citations": _citations(unique),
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


def record_resolve(text: str, pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    value = str(text or "").strip()
    candidates: list[dict[str, Any]] = []
    routing = resolve_routing(value, pack.get("rules", []))
    for route in routing:
        candidates.append({
            "record_type": route["record_type"], "score": 0.95,
            "reason": "分类路由命中工序", "form_no": route.get("form_no"),
            "source_locator": route.get("source_locator"),
        })
    record_types = sorted({field.get("record_type") for field in pack.get("objects", {}).get("fields", [])
                           if field.get("record_type")})
    for record in record_types:
        short = str(record).replace("记录", "").replace("工程", "")
        if short and short in value:
            candidates.append({"record_type": record, "score": 0.7,
                               "reason": f"文本包含「{short}」", "form_no": None})
    for case in pack.get("objects", {}).get("cases", []):
        process = str(case.get("process") or "")
        if process and process in value:
            candidates.append({"record_type": case.get("record_type"), "score": 0.8,
                               "reason": f"范本工序「{process}」", "case_id": case.get("case_id")})
    deduped: dict[tuple, dict[str, Any]] = {}
    for item in candidates:
        key = (item["record_type"], item.get("form_no"))
        if key not in deduped or item["score"] > deduped[key]["score"]:
            deduped[key] = item
    ordered = sorted(deduped.values(), key=lambda item: item["score"], reverse=True)
    return {
        "ok": bool(ordered),
        "reply": (f"候选记录类型 {len(ordered)} 个；请按材料选择，不要强行归类。"
                  if ordered else "没有从材料中识别出记录类型，请补充工序/日期/部位。"),
        "data": {"candidates": ordered},
        "citations": _citations([item.get("source_locator") for item in ordered]),
    }


def process_path(start: str, pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    needle = str(start or "").strip()
    if not needle:
        return {"ok": False, "reply": "需要起点（记录类型/输入/输出）。", "data": {"paths": []}, "citations": []}
    results = []
    for graph in pack.get("objects", {}).get("graphs", []):
        nodes = {node["id"]: node for node in graph.get("nodes", [])}
        starts = [node for node in nodes.values() if needle in str(node.get("label") or "")]
        if not starts:
            continue
        adjacency: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for edge in graph.get("edges", []):
            source, target = edge.get("source"), edge.get("target")
            if source in nodes and target in nodes:
                adjacency.setdefault(source, []).append((target, edge))
                adjacency.setdefault(target, []).append((source, edge))
        for start_node in starts[:1]:
            queue = [start_node["id"]]
            seen = {start_node["id"]}
            labels = [start_node.get("label")]
            used_edges = []
            while queue:
                current = queue.pop(0)
                for neighbour, edge in adjacency.get(current, []):
                    if neighbour in seen:
                        continue
                    seen.add(neighbour)
                    queue.append(neighbour)
                    labels.append(nodes[neighbour].get("label"))
                    used_edges.append(edge)
            results.append({"graph": graph.get("graph_id"), "nodes": labels,
                            "edges": used_edges, "source_locator": graph.get("source_locator")})
    return {
        "ok": bool(results),
        "reply": f"找到 {len(results)} 条流程路径。" if results else f"流程图里没有找到「{needle}」。",
        "data": {"paths": results},
        "citations": _citations([item.get("source_locator") for item in results]),
    }

def knowledge_query(kind: str, filters: dict[str, Any] | None = None,
                    limit: int = 20, pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    sources = {
        "cases": pack.get("objects", {}).get("cases", []),
        "fields": pack.get("objects", {}).get("fields", []),
        "ontology": pack.get("objects", {}).get("ontology", []),
        "rules": pack.get("rules", []),
        "templates": pack.get("templates", []),
        "template_index": pack.get("objects", {}).get("template_index", []),
    }
    if kind not in sources:
        return {"ok": False, "reply": f"不支持的 kind：{kind}；可用 {sorted(sources)}。",
                "data": {"items": []}, "citations": []}
    items = sources[kind]
    for key, expected in (filters or {}).items():
        if key == "q":
            needle = str(expected)
            items = [item for item in items
                     if needle in json.dumps(item, ensure_ascii=False)]
        else:
            items = [item for item in items if item.get(key) == expected]
    sliced = items[:max(1, min(int(limit or 20), 100))]
    return {
        "ok": True,
        "reply": f"{kind} 命中 {len(items)} 条，返回 {len(sliced)} 条。",
        "data": {"kind": kind, "count": len(items), "items": sliced},
        "citations": _citations([item.get("source_locator") for item in sliced]),
    }


def case_match(process: str = "", record_type: str = "", text: str = "",
               limit: int = 5, pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    needle = f"{process} {text}".strip()
    scored = []
    for case in pack.get("objects", {}).get("cases", []):
        if record_type and case.get("record_type") != canonical_record_type(record_type):
            continue
        score = 0.0
        case_process = str(case.get("process") or "")
        if process and process in case_process:
            score += 0.6
        if case_process and case_process in needle:
            score += 0.3
        for observation in case.get("required_observations") or []:
            if observation and observation in needle:
                score += 0.05
        if score > 0:
            scored.append({**case, "score": round(min(score, 1.0), 3)})
    scored.sort(key=lambda item: item["score"], reverse=True)
    sliced = scored[:max(1, min(int(limit or 5), 19))]
    return {
        "ok": bool(sliced),
        "reply": f"匹配 {len(sliced)} 个范本。" if sliced else "没有匹配的范本，请补充工序/记录类型。",
        "data": {"cases": sliced},
        "citations": _citations([item.get("source_locator") for item in sliced]),
    }


def _required_issues(event: dict[str, Any], record: str,
                     pack: dict[str, Any]) -> list[dict[str, Any]]:
    from app.services import record_field_spec

    fields_obj = event.get("fields") or {}
    if not isinstance(fields_obj, dict) or not fields_obj:
        return []
    form = str(next(iter(fields_obj.keys())) or "")
    required = record_field_spec.required_ask_fields(form)
    # 注意：record 已被 canonical_record_type 规范成「日常巡视记录」，不能只比「巡视」。
    if "巡视" in record:
        from app.services.record_fields import system_fill_sources, xunshi_system_content

        # 系统带出的栏位（口径见 app/data/record_field_policy.json）不作为缺失项：
        # 巡视内容由表式六项带出、开始时间按系统当前时间、巡视人按当前登录用户。
        # 否则用户只给部位时会被这些栏位卡住、反过来追问检查结果。
        system_filled = {
            key for key in system_fill_sources(record)
            if key != "content" or xunshi_system_content(form)
        }
        required = [
            field for field in required
            if (field.get("canonical") or field.get("key")) not in system_filled
        ]
    if not required:
        return []
    flattened: dict[str, Any] = {}
    for form_fields in fields_obj.values():
        if isinstance(form_fields, dict):
            flattened.update(form_fields)
    for key in ("section", "content", "problems", "treatment"):
        if event.get(key) and key not in flattened:
            flattened[key] = event.get(key)
    missing = [
        field for field in required
        if (field.get("canonical") or field.get("key")) not in flattened
        and field.get("key") not in flattened
    ]
    if not missing:
        return []
    p1_labels = {field.get("label") for field in pack.get("objects", {}).get("fields", [])
                 if field.get("record_type") == record}
    sys_labels = [str(field.get("label")) for field in record_field_spec.fields_of(form) if field.get("label")]
    overlap = (sum(1 for label in sys_labels if label in p1_labels) / len(sys_labels)) if sys_labels else 0.0
    severity = "error" if overlap >= 0.8 and len(sys_labels) >= 5 else "warning"
    return [{"type": "missing_required_field", "severity": severity, "event": event.get("id"),
             "form": form, "overlap": round(overlap, 3),
             "missing": [field.get("label") for field in missing][:8]}]


def validate_plan(plan: dict[str, Any], pack: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """生成前硬门禁：模板存在 + 内容约束；不校验 form key 必填映射。"""
    pack = pack or load_pack()
    rules = pack.get("rules", [])
    templates = {item.get("form_no") for item in pack.get("templates", [])}
    issues: list[dict[str, Any]] = []
    for event in plan.get("events", []):
        record = canonical_record_type(str(event.get("record_type") or ""))
        if record in {"", "待定"}:
            issues.append({"type": "missing_record_type", "severity": "error", "event": event.get("id")})
            continue
        candidates = [rule for rule in rules if rule.get("kind") == "template_select"
                      and rule.get("when", {}).get("record_type") == record]
        if candidates and not any(rule.get("then", {}).get("form_no") in templates for rule in candidates):
            issues.append({"type": "template_not_found", "severity": "warning",
                           "record_type": record, "event": event.get("id")})
        text = " ".join(str(event.get(key) or "") for key in ("content", "problems", "treatment"))
        for issue in validate_text(text, {"record_type": record}, rules):
            issues.append({**issue, "severity": "error", "event": event.get("id")})
        if record in {"见证", "见证记录"}:
            flattened: dict[str, Any] = {}
            for form_fields in (event.get("fields") or {}).values():
                if isinstance(form_fields, dict):
                    flattened.update(form_fields)
            conclusion = str(flattened.get("acceptance_result") or flattened.get("witness_accept_result") or "").strip()
            pending_tokens = ("待定", "待检", "未出", "未检测", "待报告")
            if not conclusion or any(token in conclusion for token in pending_tokens):
                issues.append({"type": "witness_conclusion_pending", "severity": "error",
                               "event": event.get("id"), "value": conclusion})
        issues.extend(_required_issues(event, record, pack))
        from app.services.knowledge_compiler.value_types import validate_plan_fields

        issues.extend(validate_plan_fields(record, event.get("fields") or {}, pack))
    return issues

def text_search(query: str, limit: int = 10, pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    needle = str(query or "").strip()
    if not needle:
        return {"ok": False, "reply": "需要检索词。", "data": {"hits": []}, "citations": []}
    pools = [
        ("case", pack.get("objects", {}).get("cases", [])),
        ("field", pack.get("objects", {}).get("fields", [])),
        ("ontology", pack.get("objects", {}).get("ontology", [])),
        ("rule", pack.get("rules", [])),
        ("template", pack.get("templates", [])),
    ]
    hits = []
    for kind, items in pools:
        for item in items:
            text = json.dumps(item, ensure_ascii=False)
            if needle in text:
                hits.append({"kind": kind, "item": item, "locator": item.get("source_locator")})
    sliced = hits[:max(1, min(int(limit or 10), 50))]
    return {
        "ok": bool(sliced),
        "reply": f"知识包文本命中 {len(hits)} 条，返回 {len(sliced)} 条。" if sliced else "知识包里没有命中。",
        "data": {"query": needle, "hits": sliced},
        "citations": _citations([item.get("locator") for item in sliced]),
    }


def read_source(doc: str = "", line: int | None = None, sheet: str = "",
                row: int | None = None, limit: int = 20,
                pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    matches = []
    pools = [
        ("case", pack.get("objects", {}).get("cases", [])),
        ("field", pack.get("objects", {}).get("fields", [])),
        ("ontology", pack.get("objects", {}).get("ontology", [])),
        ("binding", pack.get("objects", {}).get("bindings", [])),
        ("rule", pack.get("rules", [])),
        ("template", pack.get("templates", [])),
    ]
    for kind, items in pools:
        for item in items:
            locator = item.get("source_locator") or {}
            if doc and locator.get("doc") != doc:
                continue
            if line is not None and locator.get("line") != line:
                continue
            if sheet and locator.get("sheet") != sheet:
                continue
            if row is not None and locator.get("row") != row:
                continue
            matches.append({"kind": kind, "item": item, "locator": locator})
    sliced = matches[:max(1, min(int(limit or 20), 100))]
    return {
        "ok": bool(sliced),
        "reply": f"按 locator 命中 {len(sliced)} 个对象。" if sliced else "没有匹配 locator 的对象。",
        "data": {"items": sliced},
        "citations": _citations([item.get("locator") for item in sliced]),
    }


def approval_get(kind: str = "", query: str = "", limit: int = 10,
                 pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    needle = str(query or "").strip()
    matches = [
        item for item in pack.get("approvals", [])
        if (not kind or item.get("kind") == kind)
        and (not needle or needle in str(item.get("label") or ""))
    ]
    sliced = matches[:max(1, min(int(limit or 10), 50))]
    return {
        "ok": bool(sliced),
        "reply": f"审批对象命中 {len(sliced)} 条。" if sliced else "没有匹配的审批对象。",
        "data": {"approvals": sliced},
        "citations": _citations([item.get("source_locator") for item in sliced]),
    }


def approval_decide(record_type: str = "", project_type: str = "",
                    facts: dict[str, Any] | None = None,
                    pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    approvals = pack.get("approvals") or []
    with_applies = [item for item in approvals if item.get("applies_to")]
    coverage = round(len(with_applies) / len(approvals), 4) if approvals else 0.0

    def _match(item: dict[str, Any]) -> bool:
        applies = item.get("applies_to")
        if not isinstance(applies, dict):
            return False
        if record_type and applies.get("record_type") and applies.get("record_type") != record_type:
            return False
        if project_type and applies.get("project_type") and applies.get("project_type") != project_type:
            return False
        return bool(applies.get("record_type") or applies.get("project_type"))

    applicable = [item for item in with_applies if _match(item)]
    if not approvals:
        decision, reason = "needs_review", "知识包没有审批对象"
        selected = None
    elif applicable:
        selected = applicable[0]
        if selected.get("steps"):
            decision = "required"
            reason = "匹配到审批对象"
        else:
            decision, reason = "needs_review", "审批对象缺少 steps"
    elif coverage >= 1.0:
        decision = "not_required"
        reason = "全部审批对象均有 applies_to，且无匹配"
        selected = None
    else:
        decision = "needs_review"
        reason = "审批对象缺少 applies_to，无法判断是否适用"
        selected = None
    steps = list((selected or {}).get("steps") or [])
    return {
        "ok": True,
        "reply": {"required": f"需要审批：{' → '.join(steps) or '已匹配审批对象'}。",
                  "not_required": "未匹配到适用审批对象。",
                  "needs_review": "审批适用性不足，需人工确认（不能推断“不需要”）。"}[decision],
        "data": {
            "record_type": record_type, "project_type": project_type,
            "decision": decision, "reason": reason,
            "steps": steps,
            "approval_id": (selected or {}).get("approval_id"),
            "applicability_coverage": coverage,
            "missing_facts": [] if selected else ["applies_to"],
            "facts": facts or {},
        },
        "citations": _citations([(selected or {}).get("source_locator")] if selected else []),
    }


def table_query(query: str = "", sheet: str = "", limit: int = 20,
                pack: dict[str, Any] | None = None) -> dict[str, Any]:
    pack = pack or load_pack()
    needle = str(query or "").strip()
    matches: list[dict[str, Any]] = []
    for table in pack.get("objects", {}).get("tables", []):
        if sheet and table.get("sheet") != sheet:
            continue
        for row in table.get("rows", []):
            if needle and needle not in str(row.get("text") or ""):
                continue
            matches.append({
                "table_id": table.get("table_id"),
                "doc": table.get("doc"),
                "sheet": table.get("sheet"),
                "row": row.get("row"),
                "text": row.get("text"),
                "cells": row.get("cells"),
            })
    sliced = matches[:max(1, min(int(limit or 20), 100))]
    return {
        "ok": bool(sliced),
        "reply": f"表格命中 {len(matches)} 行，返回 {len(sliced)} 行。" if sliced else "表格里没有命中。",
        "data": {"query": needle, "sheet": sheet, "rows": sliced},
        "citations": _citations([{"doc": item["doc"], "sheet": item["sheet"], "row": item["row"]}
                                 for item in sliced]),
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
    from app.services.knowledge_compiler.value_types import normalize_field, validate_fields

    type_issues = validate_fields(record, fields or {}, pack)
    type_errors = [issue for issue in type_issues if issue.get("severity") == "error"]
    typed = [field for field in all_fields
             if field.get("record_type") == record
             and normalize_field(field).get("base") != "unknown"]
    ok = template.get("ok") and not missing and not text_issues and not type_errors
    return {
        "ok": ok,
        "reply": ("草稿校验通过。" if ok else
                  f"缺 {len(missing)} 个必填字段、{len(text_issues)} 条内容问题、"
                  f"{len(type_errors)} 条类型问题。"),
        "data": {
            "record_type": record, "missing_fields": missing,
            "content_issues": text_issues, "type_issues": type_issues,
            "template": template.get("data"),
            "required_count": len(required), "typed_count": len(typed),
        },
        "citations": _citations([field.get("source_locator") for field in required][:10]),
    }
