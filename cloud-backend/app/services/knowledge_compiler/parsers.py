"""把 md/xlsx/svg/html 解析成可定位的源单元。"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from app.services.knowledge_compiler.models import SourceDocument, SourceUnit


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:16]


def _unit(doc: str, kind: str, locator: dict[str, Any], text: str, index: int) -> SourceUnit:
    return SourceUnit(
        unit_id=f"{doc}:{kind}:{index}",
        doc=doc,
        kind=kind,
        locator=locator,
        text=text,
        hash=_sha(text),
    )


def parse_markdown(path: Path) -> SourceDocument:
    raw = path.read_text(encoding="utf-8", errors="ignore")
    lines = raw.splitlines()
    units: list[SourceUnit] = []
    for index, line in enumerate(lines, 1):
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            units.append(_unit(path.name, "heading", {"line": index, "level": len(heading.group(1))}, heading.group(2).strip(), index))
            continue
        if line.strip().startswith("|"):
            units.append(_unit(path.name, "table_row", {"line": index}, line.strip(), index))
        elif re.match(r"^\s*[-*]\s+", line):
            units.append(_unit(path.name, "bullet", {"line": index}, line.strip(), index))
    return SourceDocument(
        path=str(path), name=path.name, doc_type="markdown",
        sha256=hashlib.sha256(raw.encode("utf-8", "ignore")).hexdigest(), units=units,
    )


def parse_xlsx(path: Path) -> SourceDocument:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    units: list[SourceUnit] = []
    try:
        for ws in wb.worksheets:
            for row_index, row in enumerate(ws.iter_rows(values_only=True), 1):
                cells = []
                for col_index, value in enumerate(row, 1):
                    if value is None or not str(value).strip():
                        continue
                    cells.append({"col": col_index, "value": str(value).strip()})
                if not cells:
                    continue
                text = " | ".join(cell["value"] for cell in cells)
                units.append(_unit(path.name, "sheet_row", {
                    "sheet": ws.title, "row": row_index, "cells": cells,
                }, text, len(units) + 1))
    finally:
        wb.close()
    return SourceDocument(
        path=str(path), name=path.name, doc_type="xlsx",
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(), units=units,
    )


def parse_svg(path: Path) -> SourceDocument:
    text = path.read_text(encoding="utf-8", errors="ignore")
    units: list[SourceUnit] = []
    title = re.search(r"<title>(.*?)</title>", text, re.S)
    if title:
        units.append(_unit(path.name, "svg_title", {"title": title.group(1).strip()}, title.group(1).strip(), 1))
    for index, match in enumerate(re.finditer(r"<text\b[^>]*>(.*?)</text>", text, re.S), 1):
        value = re.sub(r"<[^>]+>", "", match.group(1)).strip()
        if value:
            units.append(_unit(path.name, "svg_text", {"text_index": index}, value, len(units) + 1))
    for index, match in enumerate(re.finditer(r"<rect\b", text), 1):
        units.append(_unit(path.name, "svg_node", {"node_index": index}, "", len(units) + 1))
    for index, match in enumerate(re.finditer(r"<(?:line|path)\b[^>]*marker-end", text), 1):
        units.append(_unit(path.name, "svg_edge", {"edge_index": index}, "", len(units) + 1))
    return SourceDocument(
        path=str(path), name=path.name, doc_type="svg",
        sha256=hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest(), units=units,
    )


def parse_html(path: Path) -> SourceDocument:
    text = path.read_text(encoding="utf-8", errors="ignore")
    units: list[SourceUnit] = []
    for index, match in enumerate(re.finditer(r"<(h[1-3])\b[^>]*>(.*?)</\1>", text, re.S | re.I), 1):
        value = re.sub(r"<[^>]+>", "", match.group(2)).strip()
        if value:
            units.append(_unit(path.name, "html_heading", {
                "heading_index": index, "level": match.group(1).lower(),
            }, value, len(units) + 1))
    return SourceDocument(
        path=str(path), name=path.name, doc_type="html",
        sha256=hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest(), units=units,
    )


def parse_document(path: Path) -> SourceDocument:
    suffix = path.suffix.lower()
    if suffix in {".md", ".markdown"}:
        return parse_markdown(path)
    if suffix in {".xlsx", ".xlsm"}:
        return parse_xlsx(path)
    if suffix == ".svg":
        return parse_svg(path)
    if suffix in {".html", ".htm"}:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        if "<svg" in raw.lower():
            return parse_svg(path)
        return parse_html(path)
    return SourceDocument(path=str(path), name=path.name, doc_type="unknown",
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest(), units=[])
