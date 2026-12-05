"""ValueType 规范化与确定性校验测试。"""
from __future__ import annotations

import unittest

from app.services.knowledge_compiler import runtime
from app.services.knowledge_compiler.value_types import (
    normalize_field, normalize_fields, validate_fields, validate_value,
)


def _field(label: str, type_hint: str) -> dict:
    return {"label": label, "type_hint": type_hint, "required": True,
            "record_type": "测试", "source_locator": {"doc": "x"}}


def _valid_for(field: dict) -> str:
    value_type = normalize_field(field)
    base = value_type["base"]
    if base == "date":
        return "2026-12-04"
    if base == "datetime":
        return "2026-12-04 09:00"
    if base == "number":
        return "8"
    if base == "enum":
        return (value_type.get("enum_values") or ["是"])[0]
    if base == "boolean":
        return "是"
    if base == "signature":
        return "张三"
    if base == "year_month":
        return "2026-12"
    return "正常"


class ValueTypeTest(unittest.TestCase):
    def test_coverage(self):
        pack = runtime.load_pack()
        fields = normalize_fields(pack["objects"]["fields"])
        typed = [field for field in fields if field["value_type"]["base"] != "unknown"]
        unknown = [field for field in fields if field["value_type"]["base"] == "unknown"]
        self.assertEqual(len(fields), 141)
        self.assertGreaterEqual(len(typed), 127)
        self.assertLessEqual(len(unknown), 14)

    def test_enum_values(self):
        field = _field("天气", "枚举（晴/多云/阴/雨/大风等）")
        value_type = normalize_field(field)
        self.assertEqual(value_type["base"], "enum")
        self.assertIn("晴", value_type["enum_values"])
        self.assertNotIn("等", value_type["enum_values"])

    def test_invalid_values(self):
        cases = [
            (_field("日期", "日期"), "2026-13-40"),
            (_field("日期", "日期"), "2026-02-30"),
            (_field("日期", "日期"), "上午"),
            (_field("开始时间", "日期时间"), "2026-12-04 25:00"),
            (_field("开始时间", "日期时间"), "2026-12-04"),
            (_field("人数", "数字"), "十二"),
            (_field("人数", "数字"), "12人"),
            (_field("天气", "枚举（晴/多云/阴/雨）"), "也许"),
            (_field("是否合格", "文本"), ""),
            (_field("年月", "年月"), "2026-13"),
            (_field("开始时间", "日期时间"), "2026-12-04 12:60"),
            (_field("日期", "日期"), "2026/13/01"),
            (_field("人数", "数字"), "1.2.3"),
            (_field("是否完成", "ask"), "也许"),
        ]
        for field, value in cases:
            with self.subTest(field=field["label"], value=value):
                issues = validate_value(value, normalize_field(field), field["label"])
                self.assertTrue([issue for issue in issues if issue["severity"] == "error"])

    def test_signature_pending_is_warning(self):
        issues = validate_value("待补", normalize_field(_field("签名", "文本（签章控件）")), "签名")
        self.assertEqual([issue["code"] for issue in issues], ["SIGNATURE_PENDING"])
        self.assertEqual(issues[0]["severity"], "warning")

    def test_unknown_is_warning(self):
        issues = validate_value("x", normalize_field(_field("备注", "")), "备注")
        self.assertEqual(issues[0]["severity"], "warning")

    def test_time_order(self):
        pack = runtime.load_pack()
        fields = {
            "旁站开始时间（年 月 日 时 分）": "2026-12-04 11:00",
            "旁站结束时间（年 月 日 时 分）": "2026-12-04 09:00",
        }
        issues = validate_fields("旁站记录", fields, pack)
        self.assertIn("TIME_ORDER", [issue["code"] for issue in issues])

    def test_plan_value_gate(self):
        bad = {"events": [{"id": "e1", "record_type": "旁站记录", "content": "施工",
                           "fields": {"gd_b_212_pangzhan": {"date": "2026-13-40", "section": "k10"}}}]}
        codes = [issue.get("code") for issue in runtime.validate_plan(bad)]
        self.assertIn("INVALID_DATE", codes)

        label_bad = {"events": [{"id": "e1", "record_type": "旁站记录", "content": "施工",
                                 "fields": {"gd_b_212_pangzhan": {"日期": "2026-13-40"}}}]}
        self.assertIn("INVALID_DATE", [issue.get("code") for issue in runtime.validate_plan(label_bad)])

        enum_bad = {"events": [{"id": "e1", "record_type": "旁站记录", "content": "施工",
                                "fields": {"gd_b_212_pangzhan": {"weather": "也许"}}}]}
        self.assertIn("INVALID_ENUM", [issue.get("code") for issue in runtime.validate_plan(enum_bad)])

        valid = {"events": [{"id": "e1", "record_type": "旁站记录", "content": "施工",
                             "fields": {"gd_b_212_pangzhan": {"date": "2026-12-04", "section": "k10"}}}]}
        self.assertNotIn("INVALID_DATE", [issue.get("code") for issue in runtime.validate_plan(valid)])

    def test_approval_decide(self):
        current = runtime.approval_decide("旁站记录", "市政")
        self.assertEqual(current["data"]["decision"], "needs_review")
        self.assertEqual(current["data"]["applicability_coverage"], 0.0)

        pack = runtime.load_pack()
        synthetic = {
            "approvals": [
                {"approval_id": "a1", "kind": "signoff_chain",
                 "applies_to": {"record_type": "旁站记录"}, "steps": ["提交", "复核", "签认"],
                 "source_locator": {"doc": "x.html", "node_id": "n1"}},
            ]
        }
        matched = runtime.approval_decide("旁站记录", "市政", pack=synthetic)
        self.assertEqual(matched["data"]["decision"], "required")
        self.assertEqual(matched["data"]["steps"], ["提交", "复核", "签认"])

        no_match = runtime.approval_decide("验收记录", "市政", pack=synthetic)
        self.assertEqual(no_match["data"]["decision"], "not_required")

        partial = {"approvals": [
            {"approval_id": "a1", "applies_to": {"record_type": "旁站记录"}, "steps": ["签认"]},
            {"approval_id": "a2", "steps": []},
        ]}
        self.assertEqual(runtime.approval_decide("验收记录", pack=partial)["data"]["decision"],
                         "needs_review")

    def test_pangzhan_all_valid(self):
        pack = runtime.load_pack()
        fields = {}
        for field in pack["objects"]["fields"]:
            if field.get("record_type") != "旁站记录" or not field.get("required"):
                continue
            fields[field["label"]] = _valid_for(field)
        result = runtime.validate_draft("旁站记录", fields, "施工正常")
        self.assertTrue(result["ok"], result["data"])
        self.assertGreaterEqual(result["data"]["typed_count"], 10)

    def test_pangzhan_invalid_date(self):
        pack = runtime.load_pack()
        fields = {}
        for field in pack["objects"]["fields"]:
            if field.get("record_type") != "旁站记录" or not field.get("required"):
                continue
            fields[field["label"]] = _valid_for(field)
        fields["日期"] = "2026-13-40"
        result = runtime.validate_draft("旁站记录", fields, "施工正常")
        self.assertFalse(result["ok"])
        self.assertIn("INVALID_DATE", [issue["code"] for issue in result["data"]["type_issues"]])


if __name__ == "__main__":
    unittest.main()
