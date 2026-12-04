"""统计监理知识材料的结构指标，输出 JSON；用于设计证据，不修改源文件。

用法：
  python scripts/knowledge_material_metrics.py --desktop C:\\Users\\NJHTR\\Desktop --out docs/knowledge-material-metrics.json
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from openpyxl import load_workbook

MD_FILES = [
    "旁站记录范本汇编（19类工序）.md",
    "每日资料生成_填表映射.md",
    "每日资料生成规则.md",
    "工程影像资料分类标准.md",
    "工程影像资料分类标准(1).md",
    "统表资料收集清单.md",
]
XLSX_FILES = [
    "监理通各记录关键字（草稿）(1).xlsx",
    "关键工序监理验收要点表-修1.xlsx",
]
HTML_FILES = [
    "多记录生成文书与审批分流图.html",
    "个人工作记录生成与兜底规则图.html",
    "记录分流总图.html",
    "监理日志项目级自动任务机制图.html",
    "七类资料分类图.html",
    "智慧监理系统_工作记录原型_记录分流版.html",
]


def md_metrics(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()
    headings = [line for line in lines if line.startswith("#")]
    return {
        "file": path.name,
        "lines": len(lines),
        "chars": len(text),
        "headings": len(headings),
        "h2": sum(1 for h in headings if h.startswith("## ")),
        "h3": sum(1 for h in headings if h.startswith("### ")),
        "table_rows": sum(1 for line in lines if line.strip().startswith("|")),
        "bullets": sum(1 for line in lines if re.match(r"^\s*[-*]\s+", line)),
        "numbered": sum(1 for line in lines if re.match(r"^\s*\d+\.\s+", line)),
        "numbered_h2": sum(1 for h in headings if re.match(r"^## \d+\.", h)),
        "letter_h3": sum(1 for h in headings if re.match(r"^### [A-Z]", h)),
    }


def xlsx_metrics(path: Path) -> dict:
    wb = load_workbook(path, read_only=True, data_only=True)
    sheets = []
    for ws in wb.worksheets:
        nonempty_cells = 0
        nonempty_rows = 0
        for row in ws.iter_rows(values_only=True):
            values = [value for value in row if value is not None and str(value).strip()]
            if values:
                nonempty_rows += 1
                nonempty_cells += len(values)
        sheets.append({
            "name": ws.title,
            "rows": ws.max_row,
            "cols": ws.max_column,
            "nonempty_cells": nonempty_cells,
            "nonempty_rows": nonempty_rows,
        })
    wb.close()
    return {"file": path.name, "sheets": sheets}


def html_metrics(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="ignore")
    title = re.search(r"<title>(.*?)</title>", text, re.S)
    return {
        "file": path.name,
        "rect_nodes": len(re.findall(r"<rect\b", text)),
        "text_nodes": len(re.findall(r"<text\b", text)),
        "arrow_edges": len(re.findall(r"<(?:line|path)\b[^>]*marker-end", text)),
        "title": title.group(1).strip() if title else "",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--desktop", default=r"C:\Users\NJHTR\Desktop")
    parser.add_argument("--out", default="docs/knowledge-material-metrics.json")
    args = parser.parse_args()
    desktop = Path(args.desktop)
    payload = {
        "markdown": [md_metrics(desktop / name) for name in MD_FILES],
        "xlsx": [xlsx_metrics(desktop / name) for name in XLSX_FILES],
        "html": [html_metrics(desktop / name) for name in HTML_FILES],
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(args.out)


if __name__ == "__main__":
    main()
