"""知识编译器 P0 解析/去重/覆盖率测试。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from app.services.knowledge_compiler.parsers import parse_document, parse_svg, parse_xlsx
from app.services.knowledge_compiler.inventory import build_inventory, coverage, write_report
from app.services.knowledge_compiler.extractors import (
    extract_bindings,
    extract_cases,
    extract_fields,
    extract_ontology,
    extract_process_graph,
    extract_rule_candidates,
)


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

    def test_extract_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.md"
            path.write_text(
                "## 1. 静压桩施工（第2页）\n施工情况：\n- 人员到位\n"
                "监理情况：\n- 垂直度符合\n问题与处理：无异常\n",
                encoding="utf-8",
            )
            cases = extract_cases(path)
            self.assertEqual(len(cases), 1)
            self.assertEqual(cases[0]["process"], "静压桩施工")
            self.assertEqual(len(cases[0]["required_observations"]), 2)

    def test_extract_fields_forward_fills_merged_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fields.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "字段清单"
            ws.append(["序号", "名称", "各专业作业人数", "由系统生成", "是否必填", "类型", "备注"])
            ws.append([1, "旁站记录", "基本信息", "工程项目名称", "是", "是", "文本"])
            ws.append([None, None, None, "编号", "是", "是", "文本"])
            ws.merge_cells("B2:B3")
            ws.merge_cells("C2:C3")
            wb.save(path)
            fields = extract_fields(path)
            self.assertEqual(len(fields), 2)
            self.assertEqual(fields[1]["record_type"], "旁站记录")
            self.assertEqual(fields[1]["section"], "基本信息")

    def test_extract_ontology(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "taxonomy.md"
            path.write_text(
                "### X 巡视\n**定义**：现场巡回检查\n1. 无待验收对象\n2. 无取样动作\n",
                encoding="utf-8",
            )
            terms = extract_ontology(path)
            self.assertEqual(len(terms), 1)
            self.assertEqual(terms[0]["code"], "X")
            self.assertEqual(len(terms[0]["criteria"]), 2)

    def test_extract_bindings_marks_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.md"
            path.write_text(
                "## 三、市政监-24\n| 内容 | 坐标 |\n|---|---|\n| 部位 | r3c1 append |\n"
                "## 二、模板自带示例值\n| 值 | 坐标 |\n|---|---|\n| 4114 | r5c5 |\n",
                encoding="utf-8",
            )
            bindings = extract_bindings(path)
            kinds = {item["kind"] for item in bindings}
            self.assertIn("binding", kinds)
            self.assertIn("template_example", kinds)

    def test_rule_candidates_skip_table_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rules.md"
            path.write_text(
                "## 一、规则\n1. 第一条\n| 资料 | 触发 |\n|---|---|\n| 日志 | 每天 |\n",
                encoding="utf-8",
            )
            rules = extract_rule_candidates(path)
            self.assertEqual(len(rules), 2)
            self.assertTrue(all("资料" not in item["text"] for item in rules))

    def test_process_graph_line_and_path_edges(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "graph.html"
            path.write_text(
                '<svg><rect x="0" y="0" width="10" height="10"/>'
                '<text x="2" y="5">A</text>'
                '<line x1="0" y1="0" x2="10" y2="10" marker-end="url(#a)"/>'
                '<path d="M0 0 L10 10" marker-end="url(#a)"/></svg>',
                encoding="utf-8",
            )
            graph = extract_process_graph(path)
            self.assertEqual(len(graph["nodes"]), 1)
            self.assertEqual(len(graph["edges"]), 2)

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
