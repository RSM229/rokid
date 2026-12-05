"""把 P1 规则候选编译成数据化 Rule DSL，并提供通用求值。

规则是数据；本模块只做“源文本 → 结构化规则”的编译与通用匹配，
不包含记录类型到表号的路由常量（路由来自规则数据）。
"""
from __future__ import annotations

import re
from typing import Any

PATTERN_GROUPS = {
    "资料编号": ["合格证号", "检验报告号", "质量证明书编号", "发货单号", "批号", "车号"],
    "系统事项": ["影像归档", "影像张数", "分类统计", "影像台账", "收方影像清单", "已落档", "已收施工日报"],
    "资料缺口": ["待补", "待补拍", "待核", "未收", "待实施", "跟踪中", "催收中", "平行检验 0 次"],
    "规范判定": ["参数表范围", "表内", "表外材料", "不用见证检验", "不实施旁站"],
}

RECORD_ALIASES = [
    "旁站", "旁站记录", "巡视", "巡视记录", "验收", "验收记录",
    "见证", "见证记录", "危大巡视", "危大工程巡视记录",
    "监理日志", "安全监理日志", "平行检验", "平行检查记录",
]


def _compile_routing(text: str, locator: dict[str, Any]) -> list[dict[str, Any]]:
    routes: list[dict[str, Any]] = []
    for segment in re.split(r"[；;。]", text):
        if "打桩" in segment and "旁站" in segment:
            groups = re.findall(r"（([^）]+)）", segment)
            process_group = next((group for group in groups if "桩" in group), "")
            processes = [part.strip() for part in re.split(r"[、／/]", process_group) if part.strip()] or ["打桩"]
            routes.append({"process_in": processes, "record_type": "旁站"})
        if "深基坑开挖" in segment and "危大" in segment:
            form = re.search(r"AQSZ-J-2\.5-\d", segment)
            routes.append({"process_in": ["深基坑开挖"], "record_type": "危大巡视",
                           "form_no": form.group(0) if form else None})
        if "一般沟槽开挖" in segment and "巡视" in segment:
            form = re.search(r"市政监-\d+", segment)
            routes.append({"process_in": ["一般沟槽开挖"], "record_type": "巡视",
                           "form_no": form.group(0) if form else None,
                           "exclude_form": "AQSZ-J-2.5-2"})
        if "水稳基层厚度钻芯" in segment and "见证" in segment:
            routes.append({"process_in": ["水稳基层厚度钻芯"], "record_type": "见证",
                           "exclude_record_type": "平行检验"})
    for route in routes:
        route["source_locator"] = locator
    return routes


def _rule(rule_id: str, kind: str, when: dict[str, Any], then: dict[str, Any],
          locator: dict[str, Any], priority: int = 100) -> dict[str, Any]:
    return {
        "rule_id": rule_id, "kind": kind, "when": when, "then": then,
        "priority": priority, "status": "compiled", "source_locator": locator,
    }


def _split(text: str) -> list[str]:
    return [part.strip() for part in text.split("|")]


def compile_rules(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    used_ids: set[str] = set()

    def unique(rule_id: str) -> str:
        candidate = rule_id
        suffix = 1
        while candidate in used_ids:
            suffix += 1
            candidate = f"{rule_id}.{suffix}"
        used_ids.add(candidate)
        return candidate

    for index, item in enumerate(candidates, 1):
        text = item.get("text") or ""
        section = item.get("section") or ""
        locator = item.get("source_locator") or {}
        cells = _split(text)
        if section.startswith("一、") and len(cells) >= 4:
            rules.append(_rule(
                unique(f"rule.generation.{index:02d}"), "generation",
                {"record_type": cells[0]},
                {"action": "generate", "trigger": cells[1], "merge": cells[2], "output": cells[3]},
                locator,
            ))
        elif section.startswith("二、") and len(cells) >= 3:
            rules.append(_rule(
                unique(f"rule.template_select.{index:02d}"), "template_select",
                {"project_type": "市政", "record_type": cells[0]},
                {"action": "select_template", "form_no": cells[1].split("《")[0].strip() or None},
                locator,
            ))
            rules.append(_rule(
                unique(f"rule.template_select.{index:02d}.building"), "template_select",
                {"project_type": "房建", "record_type": cells[0]},
                {"action": "select_template", "form_no": cells[2].split("《")[0].strip() or None},
                locator,
            ))
        elif section.startswith("三、") and len(cells) >= 2:
            rules.append(_rule(
                unique(f"rule.template_path.{index:02d}"), "template_path",
                {"record_type_in": [part.strip() for part in cells[0].split("、")]},
                {"action": "template_path", "path": cells[1]},
                locator,
            ))
        elif section.startswith("四、") and len(cells) >= 2:
            rules.append(_rule(
                unique(f"rule.naming.{index:02d}"), "naming",
                {"record_type": cells[0]},
                {"action": "naming", "pattern": " | ".join(cells[1:])},
                locator,
            ))
        elif section.startswith("五、") and item.get("row_kind") == "numbered":
            if "问题栏只写" in text:
                rules.append(_rule(
                    unique("rule.content.problem_format"), "problem_format",
                    {"record_type_in": RECORD_ALIASES},
                    {"action": "require_problem_format", "regex": r"问题：.+处理情况："},
                    locator,
                ))
            elif "危大巡视表逐项" in text:
                rules.append(_rule(
                    unique("rule.content.hazard_checkbox"), "hazard_checkbox",
                    {"record_type": "危大巡视"},
                    {"action": "require_fact_before_check", "values": ["符合", "不符合"]},
                    locator,
                ))
            elif "归类口径" in text:
                routes = _compile_routing(text, locator)
                rules.append(_rule(
                    "rule.routing.taxonomy", "routing",
                    {},
                    {"action": "routes", "routes": routes},
                    locator,
                ))
            else:
                group = next((name for name, words in PATTERN_GROUPS.items() if any(word in text for word in words)), None)
                if group:
                    rules.append(_rule(
                        unique(f"rule.content.forbid.{group}"), "forbid",
                        {"record_type_in": RECORD_ALIASES},
                        {"action": "forbid_patterns", "patterns": PATTERN_GROUPS[group]},
                        locator,
                    ))
                else:
                    rules.append(_rule(
                        unique(f"rule.content.principle.{index:02d}"), "principle",
                        {}, {"action": "note", "text": text}, locator,
                    ))
    return rules


def _matches(when: dict[str, Any], facts: dict[str, Any]) -> bool:
    for key, expected in when.items():
        if key == "record_type_in":
            if facts.get("record_type") not in expected:
                return False
        elif key == "process_in":
            process = str(facts.get("process") or "")
            if not any(word in process for word in expected):
                return False
        else:
            if facts.get(key) != expected:
                return False
    return True


def select_template(facts: dict[str, Any], rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [rule for rule in rules if rule["kind"] == "template_select" and _matches(rule["when"], facts)]


def resolve_routing(process: str, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for rule in rules:
        if rule["kind"] != "routing":
            continue
        for route in rule["then"].get("routes", []):
            if any(word in process for word in route["process_in"]):
                matched.append({**route, "source_locator": rule["source_locator"]})
    return matched


def validate_text(text: str, facts: dict[str, Any], rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for rule in rules:
        if rule["kind"] == "forbid" and _matches(rule["when"], facts):
            for pattern in rule["then"].get("patterns", []):
                if pattern in text:
                    issues.append({"rule_id": rule["rule_id"], "type": "forbidden_pattern",
                                   "pattern": pattern, "source_locator": rule["source_locator"]})
        if rule["kind"] == "problem_format" and _matches(rule["when"], facts):
            if "问题" in text and not re.search(rule["then"]["regex"], text):
                issues.append({"rule_id": rule["rule_id"], "type": "problem_format",
                               "source_locator": rule["source_locator"]})
    return issues


def conflicts(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[tuple, dict[str, Any]] = {}
    found: list[dict[str, Any]] = []
    for rule in rules:
        if rule["kind"] != "template_select":
            continue
        key = (rule["when"].get("project_type"), rule["when"].get("record_type"))
        previous = seen.get(key)
        if previous and previous["then"].get("form_no") != rule["then"].get("form_no"):
            found.append({"key": key, "left": previous, "right": rule})
        else:
            seen[key] = rule
    return found
