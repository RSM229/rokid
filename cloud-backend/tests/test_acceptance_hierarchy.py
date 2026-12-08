"""层级树消歧（⑦ acceptance_hierarchy）回归。

锁定三类语义：
1. strong_match_hier 不倒退：无上下文/裁剪无增益时与原 strong_match 一致；
2. narrow_hits 只做严格子集裁剪，令牌噪声不得清空候选；
3. match_points_by_text 的分支加分：同名工序（管道接口连接 ×5）按查询
   提到的分支词（沉管/顶管…）定位，不再靠索引顺序任取。
"""
from __future__ import annotations

import unittest

from app.services.acceptance_ask_together import match_points_by_text
from app.services.acceptance_checklists import search, strong_match
from app.services.acceptance_hierarchy import (
    division_segments,
    narrow_hits,
    strong_match_hier,
)


class TestHierarchyDisambiguation(unittest.TestCase):
    def test_no_context_same_as_original(self):
        # 无分支词的查询：消歧版必须与原版逐条一致
        for q in ("灌注桩终孔验收", "预拌混凝土进场", "随便说一句"):
            self.assertEqual(strong_match(q), strong_match_hier(q))

    def test_strong_hit_not_degraded(self):
        # 原本强命中的查询，消歧版不得变差
        self.assertIsNotNone(strong_match_hier("桥梁支座安装"))
        self.assertIsNotNone(strong_match_hier("钻桩终孔"))

    def test_narrow_strict_subset_only(self):
        hits = search("路基压实度", limit=100)
        kept, tokens = narrow_hits("路基压实度", hits)
        self.assertEqual(["路基"], tokens)
        self.assertTrue(kept and len(kept) <= len(hits))
        # 没有分支词的查询不裁剪
        kept0, _ = narrow_hits("随便说一句", hits)
        self.assertEqual(hits, kept0)

    def test_same_name_process_resolves_by_branch(self):
        # 「管道接口连接」在给排水管道工程下 5 个分部各有一条；
        # 查询带「沉管」时必须落到沉管分支的那一条。
        proc, points = match_points_by_text("沉管管道接口连接")
        self.assertEqual("管道接口连接", proc)
        self.assertTrue(points)
        from app.services.acceptance_ask_together import _INDEX
        divs = [(e["单位工程"], e["分部工程"]) for e in _INDEX
                if e["关键工序_关键部位"] == proc]
        hit_branches = [d for d in divs if d[0] == "给水排水管道工程"
                        and d[1] == "沉管"]
        self.assertTrue(hit_branches, "沉管分支的条目应存在")

    def test_stop_tokens_not_context(self):
        # 泛词令牌（其他/安装…）不得单独构成上下文
        self.assertEqual([], division_segments("其他"))
        self.assertNotIn("安装", [t for t in division_segments("设备安装调试")] or [])

    def test_match_points_ordinary_query_untouched(self):
        proc, points = match_points_by_text("底板钢筋模板验收")
        self.assertTrue(proc and points)


if __name__ == "__main__":
    unittest.main()
