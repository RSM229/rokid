"""把绑定坐标聚合成 Template，并检测 cell 冲突。"""
from __future__ import annotations

import re
from typing import Any


def _form_no(heading: str) -> str | None:
    match = re.search(r"(市政监-\d+|AQSZ-J-[\d.]+(?:-x)?|GD-B-\d+)", heading)
    return match.group(1) if match else None


def _template_id(form_no: str, heading: str) -> str:
    return (form_no or heading)[:48]


def compile_templates(bindings: list[dict[str, Any]]) -> dict[str, Any]:
    templates: dict[str, dict[str, Any]] = {}
    conflicts: list[dict[str, Any]] = []
    for binding in bindings:
        if binding.get("kind") != "binding":
            continue
        heading = binding.get("template") or ""
        form_no = _form_no(heading)
        content = binding.get("content") or ""
        if form_no == "AQSZ-J-2.5-x":
            variant = re.search(r"2\.5-\d", content)
            if variant:
                form_no = f"AQSZ-J-2.5-{variant.group(0).split('-')[-1]}"
        template_id = _template_id(form_no or heading, heading)
        template = templates.setdefault(template_id, {
            "template_id": template_id,
            "form_no": form_no,
            "heading": heading,
            "bindings": [],
            "cells": {},
            "source_locator": binding.get("source_locator"),
            "source_locators": [],
        })
        if binding.get("source_locator"):
            template["source_locators"].append(binding["source_locator"])
        template["bindings"].append(binding)
        cell = f"{binding['row']},{binding['col']}"
        previous = template["cells"].get(cell)
        if previous and previous.get("mode") == "cover" and binding.get("mode") == "cover":
            conflicts.append({
                "template_id": template_id, "row": binding["row"], "col": binding["col"],
                "left": previous.get("content"), "right": binding.get("content"),
            })
        else:
            template["cells"][cell] = binding
    for template in templates.values():
        template["binding_count"] = len(template["bindings"])
    return {"templates": list(templates.values()), "conflicts": conflicts}
