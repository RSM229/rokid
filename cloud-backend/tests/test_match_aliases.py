"""同义词典（⑤ aliases）回归：别名→规范词展开在词表/打分两条路径都生效。

词典配置在 app/data/agent_match_config.json ``aliases``，改词条即时生效；
本测试只锁定机制语义，不锁定具体词条数量。
"""
from __future__ import annotations

import unittest

from app.services.acceptance_ask_together import match_points_by_text
from app.services.acceptance_checklists import search, strong_match
from app.services.match_config import ALIAS_TO_CANONICAL, canonicalize_text


class TestAliasExpansion(unittest.TestCase):
    def test_canonicalize_replaces_alias_with_canonical(self):
        self.assertEqual(canonicalize_text("砼养护"), "混凝土养护")
        self.assertEqual(canonicalize_text("钻桩终孔"), "灌注桩终孔")
        self.assertEqual(canonicalize_text(""), "")
        self.assertEqual(canonicalize_text("普通现场描述"), "普通现场描述")

    def test_alias_direction_no_reverse_loop(self):
        # 子串型别名（静载 ⊂ 静载试验）：文本已是全称时不得重复展开
        self.assertEqual(canonicalize_text("静载试验"), "静载试验")
        # 裸别名仍要展开
        self.assertEqual(canonicalize_text("静载"), "静载试验")
        # 规范词不能反过来当别名（防替换环）
        for alias, canonical in ALIAS_TO_CANONICAL.items():
            self.assertNotIn(canonical, alias,
                             f"规范词 {canonical} 是别名 {alias} 的子串，替换会污染")

    def test_keyword_path_uses_alias(self):
        # 「砼养护」原本一个词表关键词都命中不了；展开后走确定性词表路径
        proc, points = match_points_by_text("砼养护")
        self.assertTrue(proc and points,
                        "砼→混凝土 展开后词表路径应命中含「混凝土」的工序")

    def test_search_path_uses_alias(self):
        # 「钻桩终孔」规范写法是「灌注桩终孔验收」，别名展开后应强命中
        hits = search("钻桩终孔", limit=5)
        self.assertTrue(hits)
        self.assertEqual("灌注桩终孔验收", hits[0]["item"])
        self.assertIsNotNone(strong_match("钻桩终孔"))

    def test_normal_query_unaffected(self):
        # 展开是纯增益：原本能命中的查询，结果集不应被别名替换破坏
        self.assertIsNotNone(strong_match("混凝土浇筑前的钢筋隐蔽验收"))
        proc, points = match_points_by_text("底板钢筋模板验收")
        self.assertTrue(proc and points)

    def test_unknown_alias_left_alone(self):
        # 未收录的词不做任何替换（不臆造）
        self.assertEqual(canonicalize_text("注浆压实"), "注浆压实")


if __name__ == "__main__":
    unittest.main()
