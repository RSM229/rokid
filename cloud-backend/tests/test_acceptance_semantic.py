"""要点语义检索兜底（acceptance_semantic / match_points_with_fallback）回归。

约束：
- 词表路径行为不变：test_agent_split_confirm.py:180 锁死 ``("", [])``，因此
  ``match_points_by_text`` 本体不许有语义副作用，兜底只在新入口生效。
- 本地无嵌入模型时（models/bge-small-zh-v1.5 缺失），兜底必须优雅降级为
  空结果而不是抛异常——这正是生产容器的降级安全网。
- 模型可用的环境里（生产容器），额外验证真实检索的非空合理性。
"""
from __future__ import annotations

import unittest

from app.services import acceptance_semantic, embedding
from app.services.acceptance_ask_together import (
    match_points_by_text,
    match_points_with_fallback,
)
from app.services.match_config import SEMANTIC_FALLBACK


class TestSemanticFallback(unittest.TestCase):
    def setUp(self) -> None:
        acceptance_semantic.reset_index()

    def tearDown(self) -> None:
        acceptance_semantic.reset_index()

    # --- 开关门 ---
    def test_disabled_returns_empty(self):
        original = dict(SEMANTIC_FALLBACK)
        SEMANTIC_FALLBACK["enabled"] = False
        try:
            self.assertEqual([], acceptance_semantic.semantic_search("底板钢筋模板验收"))
        finally:
            SEMANTIC_FALLBACK.clear()
            SEMANTIC_FALLBACK.update(original)

    # --- 降级安全网：本地/无模型环境兜底必须返回空而非抛异常 ---
    def test_degrades_gracefully_without_model(self):
        if embedding.available():
            self.skipTest("本机存在嵌入模型，降级用例不适用")
        self.assertEqual([], acceptance_semantic.semantic_search("随便说一句"))
        self.assertEqual([], acceptance_semantic.semantic_search(""))
        proc, points = match_points_with_fallback("随便说一句")
        self.assertEqual(("", []), (proc, points))

    # --- 词表路径优先：关键词能命中的输入，兜底不得改变结果 ---
    def test_keyword_path_untouched(self):
        self.assertNotEqual(("", []), match_points_with_fallback("底板钢筋模板验收"))
        self.assertEqual(
            match_points_by_text("底板钢筋模板验收"),
            match_points_with_fallback("底板钢筋模板验收"),
        )

    # --- 真实检索（仅模型可用时执行） ---
    def test_real_search_when_model_available(self):
        if not embedding.available():
            self.skipTest("嵌入模型未就绪（本地无 models/bge-small-zh-v1.5）")
        hits = acceptance_semantic.semantic_search("现场正在给水池壁浇筑混凝土")
        self.assertTrue(hits, "模型可用时语义检索不应为空")
        for hit in hits:
            self.assertGreaterEqual(hit["score"], SEMANTIC_FALLBACK["min_score"])
            self.assertTrue(hit["item"] and hit["points"])


if __name__ == "__main__":
    unittest.main()
