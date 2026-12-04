"""知识编译器 P0 解析/去重/覆盖率测试。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from app.services.knowledge_compiler.inventory import build_inventory, coverage, write_report
from app.services.knowledge_compiler.parsers import parse_document, parse_svg, parse_xlsx


class KnowledgeCompilerTest(unittest.TestCase):
    def test_markdown_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.md"
            path.write_text("# 标题\n## 1. 工序\n- 条目\n| a | b |\n", encoding="utf-8")
            doc = parse_document(path)
            kinds = [unit.kind for unit in doc.units]
            self.assertIn("heading", kinds)
            self.assertIn("bullet", kinds)
            self.assertIn("table_row", kinds)

    def test_xlsx_rows_are_locatable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "字段"
            ws.append(["字段", "类型"])
            ws.append(["部位", "文本"])
            wb.save(path)
            doc = parse_xlsx(path)
            self.assertEqual(len(doc.units), 2)
            self.assertEqual(doc.units[1].locator["sheet"], "字段")
            self.assertEqual(doc.units[1].locator["row"], 2)

    def test_svg_nodes_and_edges(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.svg"
            path.write_text(
                '<svg><title>T</title><rect/><rect/><text>A</text>'
                '<line marker-end="url(#arrow)"/></svg>',
                encoding="utf-8",
            )
            doc = parse_svg(path)
            counts = {unit.kind for unit in doc.units}
            self.assertIn("svg_node", counts)
            self.assertIn("svg_edge", counts)
            self.assertIn("svg_text", counts)

    def test_inventory_dedupes_and_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "a.md"
            second = Path(tmp) / "b.md"
            first.write_text("# 标题\n- 同一行\n", encoding="utf-8")
            second.write_text("# 标题\n- 同一行\n", encoding="utf-8")
            inventory = build_inventory([first, second])
            self.assertEqual(inventory["totals"]["documents"], 2)
            self.assertGreaterEqual(inventory["totals"]["duplicates"], 2)
            spec = {"a.md": {"heading": 1}, "b.md": {"heading": 1}}
            rows = coverage(inventory, spec)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["ratio"], 1.0)

    def test_html_wrapping_svg_is_parsed_as_svg(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.html"
            path.write_text(
                '<html><body><svg><title>T</title><rect/>'
                '<text>A</text><line marker-end="url(#arrow)"/></svg></body></html>',
                encoding="utf-8",
            )
            doc = parse_document(path)
            kinds = {unit.kind for unit in doc.units}
            self.assertIn("svg_node", kinds)
            self.assertIn("svg_edge", kinds)

    def test_write_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.md"
            path.write_text("# 标题\n", encoding="utf-8")
            out = Path(tmp) / "report.json"
            report = write_report([path], out)
            self.assertTrue(out.exists())
            self.assertEqual(report["totals"]["documents"], 1)


if __name__ == "__main__":
    unittest.main()
