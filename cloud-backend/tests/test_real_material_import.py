"""真实素材回归：桌面「素材」目录里的施工日报 xlsx / PDF。

文件不存在时跳过（CI 环境），本地有素材时强制校验解析质量。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

_WORKDIR = os.environ.get("TMPDIR", ".")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "gdjl_real_material_test.db").replace("\\", "/"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.routers.media import _extract_pdf_blocks, _extract_xlsx_blocks  # noqa: E402
from app.services import record_import_service as svc  # noqa: E402

BASE = Path(r"C:\Users\NJHTR\Desktop\DesktopDocument\素材")
if not BASE.exists():
    BASE = Path.home() / "Desktop" / "DesktopDocument" / "素材"

XLSX_CASES = {
    "沙盛四路等4条道路工程施工日报10月31日.xlsx": ("2026-10-31", "沙盛四路", "SS-w26"),
    "沙盛四路等4条道路工程施工日报11月01日.xlsx": ("2026-11-01", "沙盛四路", "SS-w26"),
    "沙盛四路等4条道路工程施工日报11月29日.xlsx": ("2026-11-29", "沙盛四路", "SS-w26"),
}
PDF_CASES = (
    "项目日报11月1日.pdf",
    "沙盛四路等4条道路工程施工日报11月29日.pdf",
)


@unittest.skipUnless(BASE.exists(), "本地素材目录不存在")
class RealMaterialImportTest(unittest.TestCase):
    def test_daily_report_xlsx_extracts_rows_with_date_section_content(self):
        for name, (expected_date, expected_section, first_hint) in XLSX_CASES.items():
            path = BASE / name
            if not path.exists():
                self.skipTest(f"素材缺失：{name}")
            parsed = _extract_xlsx_blocks(path.read_bytes())
            self.assertIn("施工部位", parsed["tables"][0]["headers"])
            items = svc.extract_from_daily_report(
                parsed["blocks"], name, "real-hash", 2026,
            )
            self.assertGreater(len(items), 10, name)
            self.assertLess(len(items), 40, name)
            self.assertEqual(items[0]["date"], expected_date)
            self.assertEqual(items[0]["section"], expected_section)
            self.assertIn(first_hint, items[0]["content"])
            for item in items:
                self.assertTrue(item["date"], item)
                self.assertTrue(item["section"], item)
                self.assertTrue(item["content"], item)
                self.assertNotIn("明天计划", item["content"])
                self.assertEqual(item["source"]["file"], name)
                self.assertTrue(item["source"]["row"] >= 4)

    def test_daily_report_xlsx_excludes_tomorrow_plan(self):
        path = BASE / "沙盛四路等4条道路工程施工日报11月29日.xlsx"
        if not path.exists():
            self.skipTest("素材缺失")
        parsed = _extract_xlsx_blocks(path.read_bytes())
        items = svc.extract_from_daily_report(
            parsed["blocks"], path.name, "real-hash", 2026,
        )
        # 11/29 当日实际施工项应在 20 条上下；明天计划 15 条不能被算进来
        self.assertLess(len(items), 25)
        self.assertFalse(any(item["source"]["row"] >= 26 for item in items))

    def test_pdf_materials_have_text_layer(self):
        for name in PDF_CASES:
            path = BASE / name
            if not path.exists():
                self.skipTest(f"素材缺失：{name}")
            parsed = _extract_pdf_blocks(path.read_bytes())
            self.assertFalse(parsed["meta"]["scanned"], name)
            self.assertGreater(len(parsed["text"]), 500, name)
            self.assertTrue(parsed["blocks"], name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
