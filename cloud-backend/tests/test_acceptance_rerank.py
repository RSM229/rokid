"""④ LLM rerank 仲裁的回归测试（2026-12-08）。

覆盖：合并池三源构建、提示词结构、三态降级（disabled/空池/网关异常）、
resolve_acceptance_points 的路由（词表快路径不进 LLM / picked 换要点 /
discarded 弃选 / skipped 沿用兜底）。涉及真实网关的用例失败按 skip 处理
（本地无 Tailscale 模型机时不应挂 CI）。
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import acceptance_rerank as ar
from app.services import match_config


def _semantic_available() -> bool:
    try:
        from app.services.acceptance_semantic import semantic_search

        return bool(semantic_search("埋管子", limit=1))
    except Exception:  # noqa: BLE001
        return False


class TestMergedPool(unittest.TestCase):
    def test_kw_entry_in_pool(self):
        cands = ar.build_merged_candidates("打了一根桩")
        self.assertTrue(cands, "词表命中时合并池不能为空")
        self.assertEqual(cands[0]["src"], "kw")
        self.assertEqual(cands[0]["item"], "灌注桩终孔验收")
        self.assertTrue(cands[0]["split_points"], "kw 条目必须带拆分要点")

    def test_three_sources_dedup(self):
        cands = ar.build_merged_candidates("刷了遍防水胶")
        names = [c["item"] for c in cands]
        self.assertEqual(len(names), len(set(names)), "按工序名去重")
        self.assertIn("kw", [c["src"] for c in cands])
        self.assertTrue(all(c["split_points"] for c in cands),
                        "所有候选都要有拆分要点（pick 后直接落库用）")

    def test_noise_query_empty_pool(self):
        self.assertEqual(ar.build_merged_candidates("随便说一句"), [])

    def test_pool_size_capped(self):
        cands = ar.build_merged_candidates("渗水了涂了层膜")
        self.assertLessEqual(len(cands),
                             match_config.RERANK_CFG["max_candidates"] + 3,
                             "池宽 = kw1 + search3 + vec6 去重后应受控")


class TestPromptBuild(unittest.TestCase):
    def test_messages_structure(self):
        cands = ar.build_merged_candidates("打了一根桩")
        msgs = ar.build_rerank_messages("打了一根桩", cands)
        self.assertEqual(msgs[0]["role"], "system")
        # 关键说明必须在：尾缀「验收」是栏目名（对口语判定影响实测很大）
        self.assertIn("栏目名", msgs[0]["content"])
        self.assertIn("用户说：打了一根桩", msgs[1]["content"])
        self.assertIn("1. ", msgs[1]["content"])


class TestRerankDegradation(unittest.TestCase):
    def test_disabled_skipped(self):
        old = dict(match_config.RERANK_CFG)
        try:
            match_config.RERANK_CFG["enabled"] = False
            # ar 模块持有的是同一个 dict 引用，改键即生效
            pick, status = asyncio.run(ar.rerank_candidates("埋管子", [{"item": "x"}]))
            self.assertEqual(status, "skipped")
            self.assertIsNone(pick)
        finally:
            match_config.RERANK_CFG.clear()
            match_config.RERANK_CFG.update(old)

    def test_empty_pool_skipped(self):
        pick, status = asyncio.run(ar.rerank_candidates("随便说一句", []))
        self.assertEqual(status, "skipped")
        self.assertIsNone(pick)


@unittest.skipUnless(_semantic_available(), "本地无 bge 模型，跳过路由用例")
class TestResolveAcceptancePoints(unittest.TestCase):
    """resolve_acceptance_points 的四路路由（mock rerank，不依赖网关）。"""

    def _resolve(self, text):
        from app.services import split_record_confirm as src

        groups = [type("G", (), {"record_type": "验收", "hints": [text], "images": []})()]
        return asyncio.run(src.resolve_acceptance_points(groups))

    def test_kw_fast_path_no_llm(self):
        calls = []
        with patch("app.services.acceptance_rerank.rerank_candidates",
                   side_effect=lambda *_a, **_k: calls.append(1) or (None, "skipped")):
            pts, mapping = self._resolve("打了一根桩")
        self.assertEqual(calls, [], "词表命中不得进 LLM")
        self.assertIsNotNone(pts)
        self.assertEqual(pts["procedure"], "灌注桩终孔验收")
        self.assertEqual(pts["confirmed"], False)
        ident = pts["identified"]
        self.assertIn(ident, mapping)
        self.assertEqual(mapping[ident][0], "灌注桩终孔验收")

    def test_discarded_returns_none(self):
        async def _discard(*_a, **_k):
            return None, "discarded"
        with patch("app.services.acceptance_rerank.rerank_candidates",
                   side_effect=_discard):
            pts, mapping = self._resolve("渗水了涂了层膜")
        self.assertIsNone(pts, "LLM 弃选 → 无要点，走引导")
        self.assertIsNone(list(mapping.values())[0])

    def test_picked_replaces_points(self):
        fake = {"item": "涂料防水层及细部处理工序验收", "src": "vec",
                "split_points": ["① 基层处理验收", "② 涂料防水层验收", "③ 细部处理"]}

        async def _pick(*_a, **_k):
            return fake, "picked"
        with patch("app.services.acceptance_rerank.rerank_candidates",
                   side_effect=_pick):
            pts, mapping = self._resolve("渗水了涂了层膜")
        self.assertIsNotNone(pts)
        self.assertEqual(pts["procedure"], "涂料防水层及细部处理工序验收")
        self.assertEqual(pts["points"], fake["split_points"])
        self.assertEqual(pts["text"], "\n".join(fake["split_points"]))
        ident = pts["identified"]
        self.assertEqual(mapping[ident][0], "涂料防水层及细部处理工序验收")

    def test_skipped_keeps_semantic_base(self):
        async def _skip(*_a, **_k):
            return None, "skipped"
        from app.services import split_record_confirm as src

        with patch("app.services.acceptance_rerank.rerank_candidates",
                   side_effect=_skip):
            pts, mapping = self._resolve("渗水了涂了层膜")
        base = src.acceptance_points_for(
            [type("G", (), {"record_type": "验收", "hints": ["渗水了涂了层膜"],
                           "images": []})()])
        self.assertEqual(pts, base, "skipped 时必须与同步语义兜底完全一致")
        if base is not None:
            ident = base["identified"]
            self.assertEqual(mapping[ident][0], base["procedure"])


class TestLiveGateway(unittest.TestCase):
    def test_live_rerank_status_shape(self):
        """真实网关冒烟：网络不可用时 rerank 内部降级为 skipped，不应抛错。"""
        pick, status = asyncio.run(ar.rerank_candidates("渗水了涂了层膜"))
        self.assertIn(status, ("picked", "discarded", "skipped"))
        if status == "picked":
            self.assertTrue(pick.get("item"))
            self.assertTrue(pick.get("split_points"))


if __name__ == "__main__":
    unittest.main()
