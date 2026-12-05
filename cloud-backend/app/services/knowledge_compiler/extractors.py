"""P1 确定性抽取：Case/Field/Ontology/Binding/Graph/RuleCandidate。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.services.knowledge_compiler.models import SourceDocument
from app.services.knowledge_compiler.parsers import parse_document


def _locator(doc: str, **kw: Any) -> dict[str, Any]:
    return {"doc": doc, **kw}


def extract_cases(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    cases: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    section = ""
    for index, line in enumerate(lines, 1):
        heading = re.match(r"^##\s+(\d+)\.\s+(.+)$", line)
        if heading:
            title = re.sub(r"（第.*?页.*?）$", "", heading.group(2)).strip()
            current = {
                "case_id": f"case.pangzhan.{int(heading.group(1)):02d}",
                "process": title,
                "record_type": "旁站",
                "required_observations": [],
                "problem_handling": "",
                "source_locator": _locator(path.name, line=index, h2=heading.group(0).strip()),
            }
            cases.append(current)
            section = ""
            continue
        if current is None:
            continue
        if line.startswith("施工情况"):
            section = "construction"
            continue
        if line.startswith("监理情况"):
            section = "supervision"
            continue
        if line.startswith("问题与处理"):
            current["problem_handling"] = line.split("：", 1)[-1].strip()
            continue
        if line.strip().startswith("-"):
            value = line.strip()[1:].strip()
            if value and section in {"construction", "supervision"}:
                current["required_observations"].append(value)
    return cases


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def extract_fields(path: Path) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    ws = wb["字段清单"]
    fields: list[dict[str, Any]] = []
    record_type = ""
    section = ""
    for row in range(2, ws.max_row + 1):
        b = ws.cell(row=row, column=2).value
        c = ws.cell(row=row, column=3).value
        d = ws.cell(row=row, column=4).value
        if b and str(b).strip():
            record_type = re.sub(r"\s*（[^）]*）\s*$", "", _clean(b))
            section = ""
        if c and str(c).strip():
            section = _clean(c)
        if not d or not str(d).strip():
            continue
        field_label = _clean(d)
        fields.append({
            "field_id": f"field.{len(fields) + 1:03d}",
            "record_type": record_type,
            "section": section,
            "label": field_label,
            "system_generated": str(ws.cell(row=row, column=5).value or "").strip() == "是",
            "required": str(ws.cell(row=row, column=6).value or "").strip() == "是",
            "type_hint": str(ws.cell(row=row, column=7).value or "").strip(),
            "remark": str(ws.cell(row=row, column=8).value or "").strip(),
            "source_locator": _locator(path.name, sheet="字段清单", row=row, cell=f"D{row}"),
        })
    wb.close()
    return fields


def extract_ontology(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    terms: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for index, line in enumerate(lines, 1):
        heading = re.match(r"^###\s+([A-Z])\s+(.+)$", line)
        if heading:
            current = {
                "code": heading.group(1),
                "name": heading.group(2).strip(),
                "definition": "",
                "criteria": [],
                "source_locator": _locator(path.name, line=index, h3=line.strip()),
            }
            terms.append(current)
            continue
        if current is None:
            continue
        if line.startswith("**定义**"):
            current["definition"] = line.split("：", 1)[-1].strip()
        elif re.match(r"^\d+\.\s+", line) or line.strip().startswith("-"):
            value = re.sub(r"^\d+\.\s+|^-\s+", "", line.strip()).strip()
            if value:
                current["criteria"].append(value)
    return terms


def extract_bindings(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    bindings: list[dict[str, Any]] = []
    template = ""
    for index, line in enumerate(lines, 1):
        h2 = re.match(r"^##\s+(.+)$", line)
        if h2:
            template = h2.group(1).strip()
            continue
        if not line.strip().startswith("|"):
            continue
        match = re.search(r"r(\d+)c(\d+)", line)
        if not match:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        bindings.append({
            "binding_id": f"binding.{len(bindings) + 1:03d}",
            "kind": "template_example" if "示例值" in template else "binding",
            "template": template,
            "row": int(match.group(1)),
            "col": int(match.group(2)),
            "mode": "append" if ("append" in line or "追加" in line) else "cover",
            "content": cells[0] if cells else "",
            "source_locator": _locator(path.name, line=index),
        })
    return bindings


def extract_rule_candidates(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    candidates: list[dict[str, Any]] = []
    section = ""
    in_table = False
    header_seen = False
    for index, line in enumerate(lines, 1):
        h2 = re.match(r"^##\s+(.+)$", line)
        if h2:
            section = h2.group(1).strip()
            in_table = False
            header_seen = False
            continue
        if re.match(r"^\d+\.\s+", line):
            candidates.append({
                "rule_id": f"rule.candidate.{len(candidates) + 1:03d}",
                "section": section,
                "text": re.sub(r"^\d+\.\s+", "", line.strip()),
                "row_kind": "numbered",
                "source_locator": _locator(path.name, line=index),
            })
            continue
        if not line.strip().startswith("|"):
            in_table = False
            header_seen = False
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not in_table:
            in_table = True
            header_seen = False
            continue  # 表头
        if all(set(cell) <= {"-", ":"} for cell in cells if cell):
            header_seen = True
            continue  # 分隔行
        if not header_seen:
            continue
        text = " | ".join(cell for cell in cells if cell)
        if text:
            candidates.append({
                "rule_id": f"rule.candidate.{len(candidates) + 1:03d}",
                "section": section,
                "text": text,
                "row_kind": "table_row",
                "source_locator": _locator(path.name, line=index),
            })
    return candidates


def _rects(text: str) -> list[dict[str, float]]:
    result = []
    for match in re.finditer(r"<rect\b([^>]*)>", text):
        attrs = match.group(1)
        def num(name: str) -> float:
            found = re.search(rf'{name}="([\d.]+)"', attrs)
            return float(found.group(1)) if found else 0.0
        result.append({"x": num("x"), "y": num("y"), "w": num("width"), "h": num("height")})
    return result


def _texts(text: str) -> list[dict[str, Any]]:
    result = []
    for match in re.finditer(r"<text\b([^>]*)>(.*?)</text>", text, re.S):
        attrs = match.group(1)
        x = re.search(r'x="([\d.]+)"', attrs)
        y = re.search(r'y="([\d.]+)"', attrs)
        value = re.sub(r"<[^>]+>", "", match.group(2)).strip()
        if value:
            result.append({"x": float(x.group(1)) if x else 0.0,
                           "y": float(y.group(1)) if y else 0.0, "text": value})
    return result


def extract_process_graph(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    rects = _rects(text)
    texts = _texts(text)
    nodes = []
    for index, rect in enumerate(rects, 1):
        label = ""
        for item in texts:
            if rect["x"] <= item["x"] <= rect["x"] + rect["w"] and rect["y"] <= item["y"] <= rect["y"] + rect["h"]:
                label = item["text"]
                break
        nodes.append({"id": f"n{index}", "label": label, "x": rect["x"], "y": rect["y"],
                      "w": rect["w"], "h": rect["h"]})
    edges = []
    for match in re.finditer(r"<(line|path)\b([^>]*)>", text):
        tag, attrs = match.group(1), match.group(2)
        if "marker-end" not in attrs:
            continue
        if tag == "line":
            def num(name: str) -> float:
                found = re.search(rf'{name}="([\d.]+)"', attrs)
                return float(found.group(1)) if found else 0.0
            edges.append({"x1": num("x1"), "y1": num("y1"), "x2": num("x2"), "y2": num("y2")})
        else:
            d = re.search(r'd="([^"]+)"', attrs)
            numbers = [float(value) for value in re.findall(r"-?\d+(?:\.\d+)?", d.group(1))] if d else []
            if len(numbers) >= 4:
                edges.append({"x1": numbers[0], "y1": numbers[1], "x2": numbers[-2], "y2": numbers[-1]})
    for edge in edges:
        edge["source"] = _nearest_node(nodes, edge["x1"], edge["y1"])
        edge["target"] = _nearest_node(nodes, edge["x2"], edge["y2"])
    return {
        "graph_id": path.stem,
        "title": (re.search(r"<title>(.*?)</title>", text, re.S).group(1).strip()
                  if re.search(r"<title>(.*?)</title>", text, re.S) else ""),
        "nodes": nodes,
        "edges": edges,
        "source_locator": _locator(path.name),
    }


def _nearest_node(nodes: list[dict[str, Any]], x: float, y: float) -> str:
    best_id = "external"
    best_distance = float("inf")
    for node in nodes:
        cx = node["x"] + node.get("w", 0) / 2
        cy = node["y"] + node.get("h", 0) / 2
        distance = (cx - x) ** 2 + (cy - y) ** 2
        if distance < best_distance:
            best_distance = distance
            best_id = node["id"]
    return best_id


def extract_system_fields(form: str, record_type: str) -> list[dict[str, Any]]:
    """从系统字段规格导入 P1 缺失的记录类型（如见证），来源标 record_field_spec。"""
    from app.services import record_field_spec

    fields: list[dict[str, Any]] = []
    for index, field in enumerate(record_field_spec.fields_of(form), 1):
        label = str(field.get("label") or "").strip()
        if not label:
            continue
        fields.append({
            "field_id": f"field.system.{form}.{index:02d}",
            "record_type": record_type,
            "section": str(field.get("section") or ""),
            "label": label,
            "system_generated": str(field.get("kind") or "") == "auto",
            "required": bool(field.get("required")),
            "type_hint": str(field.get("kind") or ""),
            "remark": "",
            "source": "system_spec",
            "source_locator": {
                "doc": "app/services/record_field_spec.py",
                "form": form,
                "key": str(field.get("key") or field.get("canonical") or ""),
            },
        })
    return fields


def extract_tables(path: Path) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    tables: list[dict[str, Any]] = []
    try:
        for ws in wb.worksheets:
            rows = []
            for row_index, row in enumerate(ws.iter_rows(values_only=True), 1):
                cells = []
                for col_index, value in enumerate(row, 1):
                    if value is None or not str(value).strip():
                        continue
                    cells.append({"col": col_index, "value": str(value).strip()})
                if not cells:
                    continue
                rows.append({
                    "row": row_index,
                    "cells": cells,
                    "text": " | ".join(cell["value"] for cell in cells),
                })
            tables.append({
                "table_id": f"{path.stem}:{ws.title}",
                "doc": path.name,
                "sheet": ws.title,
                "rows": rows,
                "source_locator": {"doc": path.name, "sheet": ws.title},
            })
    finally:
        wb.close()
    return tables


def extract_template_index(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    entries = [
        {"line": index, "text": line.strip()}
        for index, line in enumerate(lines, 1)
        if line.strip() and not line.strip().startswith("#")
    ]
    text = "\n".join(lines)
    municipal = re.search(r"合计\s*(\d+)\s*个", text)
    word = re.search(r"共\s*(\d+)\s*份", text)
    return [{
        "index_id": "template_index.municipal",
        "doc": path.name,
        "municipal_total": int(municipal.group(1)) if municipal else None,
        "word_total": int(word.group(1)) if word else None,
        "entries": entries,
        "source_locator": {"doc": path.name, "line": 1},
    }]


def extract_all(md_paths: list[Path], xlsx_paths: list[Path], svg_paths: list[Path]) -> dict[str, Any]:
    return {
        "cases": [case for path in md_paths if "旁站" in path.name for case in extract_cases(path)],
        "fields": (
            [field for path in xlsx_paths if "关键字" in path.name for field in extract_fields(path)]
            + extract_system_fields("witness_record", "见证记录")
        ),
        "ontology": [term for path in md_paths if "影像" in path.name and "(1)" not in path.name for term in extract_ontology(path)],
        "bindings": [binding for path in md_paths if "填表映射" in path.name for binding in extract_bindings(path)],
        "rules": [rule for path in md_paths if "每日资料生成规则" in path.name for rule in extract_rule_candidates(path)],
        "graphs": [extract_process_graph(path) for path in svg_paths],
        "tables": [table for path in xlsx_paths if "关键字" in path.name or "验收要点" in path.name
                   for table in extract_tables(path)],
        "template_index": [index for path in md_paths if "统表资料收集清单" in path.name
                           for index in extract_template_index(path)],
    }
