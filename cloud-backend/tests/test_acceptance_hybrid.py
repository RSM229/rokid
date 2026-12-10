# -*- coding: utf-8 -*-
"""acceptance_hybrid（BM25+向量+层级混合检索）回归。

不连库、不调 LLM；嵌入模型缺失时自动降级（向量路 off、BM25 路 on），
锁定的是「混合层永远可出结果 + 排序不倒退 + 形状与词法路径一致」。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import acceptance_checklists, acceptance_hybrid
from app.services.acceptance_hybrid import hybrid_search


class TestHybridSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 构建一次索引（向量层是否可用取决于本机模型文件，两条路都要能跑）
        acceptance_hybrid._ensure_index()

    def test_index_built_from_items(self):
        self.assertEqual(len(acceptance_hybrid._index_entries), len(acceptance_checklists.ITEMS))
        # 至少一路可用（BM25 或向量），否则混合层无意义
        self.assertTrue(
            acceptance_hybrid._index_matrix is not None or acceptance_hybrid._bm25 is not None)

    def test_exact_process_name_top1(self):
        # 词法路径能强命中的查询，混合检索必须把该条排在首位（不倒退）
        hits = hybrid_search("钢筋笼隐蔽前验收", limit=5)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["item"], "钢筋笼隐蔽前验收")

    def test_colloquial_rephrasing_recallable(self):
        # 口述改写：词法路径命不中（「刷防水」不含任何完整工序名），
        # 向量路应把防水涂料类工序拉进候选（不锁定具体条目，只锁可召回）
        hits = hybrid_search("刷了遍防水胶", limit=5)
        self.assertTrue(hits)
        blob = " ".join(str(h.get("item") or "") + str(h.get("div") or "") for h in hits)
        self.assertIn("防水", blob)

    def test_shape_consistent_with_lexical(self):
        # 返回形状必须与 acceptance_checklists.search() 一致（kind/no/unit/div/item/points）
        hits = hybrid_search("灌注桩终孔验收", limit=3)
        self.assertTrue(hits)
        for key in ("kind", "no", "unit", "div", "item", "points"):
            self.assertIn(key, hits[0])

    def test_prefer_kind_disambiguation(self):
        # 同名/近名条目跨房建/市政时，prefer_kind 应把对应类别的条目排前
        hits = hybrid_search("钢筋", limit=8, prefer_kind="市政")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["kind"], "市政")

    def test_empty_query_returns_empty(self):
        self.assertEqual(hybrid_search("", limit=5), [])
        self.assertEqual(hybrid_search("   ", limit=5), [])

    def test_all_layers_down_returns_empty_not_raise(self):
        # 全部层不可用 → 空列表（调用方回退词法路径），绝不抛异常
        matrix, bm25 = acceptance_hybrid._index_matrix, acceptance_hybrid._bm25
        entries = acceptance_hybrid._index_entries
        try:
            acceptance_hybrid._index_matrix = None
            acceptance_hybrid._bm25 = None
            acceptance_hybrid._index_entries = []
            self.assertEqual(hybrid_search("钢筋", limit=3), [])
        finally:
            acceptance_hybrid._index_matrix = matrix
            acceptance_hybrid._bm25 = bm25
            acceptance_hybrid._index_entries = entries

    def test_fallback_to_lexical_in_scope_search(self):
        # agent_acceptance_scope.search_acceptance_items：混合层空手时回退词法路径
        from app.services import agent_acceptance_scope

        result = agent_acceptance_scope.search_acceptance_items("钢筋笼隐蔽前验收", limit=3)
        self.assertTrue(result.get("ok"))
        items = result.get("items") or []
        self.assertTrue(items)
        self.assertEqual(items[0].get("key_process"), "钢筋笼隐蔽前验收")
        # 候选必须带证据字段（check_points/source_id 是路线 A 的证据链）
        self.assertTrue(items[0].get("check_points"))
        self.assertTrue(str(items[0].get("source_id") or "").startswith("acceptance:"))


class TestExactProcessWinsOverProjectKind(unittest.TestCase):
    """🔴 2026-12-09 线上回归：市政项目说「分层施工验收」不得被 prefer_kind 带偏。

    LLM 判成 ambiguous 时，服务端确定性锁定必须兜底选中房建清单第 2 条，
    否则验收要点链路整条失效，模型按字段模板反问「部位+工序+验收类型」。
    """

    def test_exact_hit_picks_household_item_from_city_query(self):
        from app.services import agent_acceptance_scope as scope

        items = [
            {"key_process": "分层施工验收", "kind": "房建", "no": "2"},
            {"key_process": "地基处理", "kind": "市政", "no": "1"},
            {"key_process": "基坑回填", "kind": "市政", "no": "54"},
        ]
        hit = scope._exact_process_hit("记录验收工作：分层施工验收", items)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["kind"], "房建")
        self.assertEqual(hit["key_process"], "分层施工验收")

    def test_exact_hit_does_not_fire_on_vague_or_qa(self):
        from app.services import agent_acceptance_scope as scope

        items = [
            {"key_process": "分层施工验收", "kind": "房建", "no": "2"},
            {"key_process": "地基处理", "kind": "市政", "no": "1"},
        ]
        self.assertIsNone(scope._exact_process_hit("验收标准是什么", items))
        self.assertIsNone(scope._exact_process_hit("说说钢筋绑扎", items))


class TestExactLockFallback(unittest.IsolatedAsyncioTestCase):
    """LLM 判 ambiguous 时的服务端确定性兜底（异步）。"""

    async def test_lock_wins_when_llm_returns_ambiguous(self):
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": None, "confidence": 0.2, "ask_user": "请确认工序"}

        original = scope.agent_llm_json.llm_json
        scope.agent_llm_json.llm_json = fake_json
        try:
            result = await scope.resolve_acceptance_scope(
                message="分层施工验收", project=SimpleNamespace(eng_type="市政"),
            )
        finally:
            scope.agent_llm_json.llm_json = original
        self.assertEqual(result["status"], "matched")
        selected = result["selected"] or {}
        self.assertEqual(selected.get("key_process"), "分层施工验收")
        self.assertEqual(selected.get("kind"), "房建")
        self.assertGreaterEqual(selected.get("confidence"), 0.99)
        self.assertTrue(selected.get("check_points"))


class TestAcceptancePresentation(unittest.IsolatedAsyncioTestCase):
    """🔴 2026-12-09 线上回归：识别对了但用户看不到要点/验收类型候选。"""

    async def test_scope_tool_reply_carries_points_and_type_options(self):
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope
        from app.services import agent_tools_read as tr
        from app.services.agent_tool_base import ToolContext

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": 0, "confidence": 1.0,
                    "acceptance_type": "", "missing_fields": ["acceptance_type", "time"],
                    "ask_user": "请补充验收时间与类型"}

        original = scope.agent_llm_json.llm_json
        scope.agent_llm_json.llm_json = fake_json
        try:
            result = await tr.resolve_acceptance_scope(
                ToolContext(db=None, user=None, project=SimpleNamespace(eng_type="市政"),
                            message="记录验收工作：复合地基静载试验"),
                {"message": "记录验收工作：复合地基静载试验"})
        finally:
            scope.agent_llm_json.llm_json = original

        reply = result["reply"]
        self.assertIn("面向用户的回执", reply)
        self.assertIn("验收要点", reply)
        self.assertIn("①", reply)
        # 🔴 验收类型按真源陈述带出，不再列候选反问
        self.assertIn("验收类型：", reply)
        self.assertNotIn("验收类型请选", reply)
        self.assertIn("隐蔽工程", reply)
        self.assertIn("验收时间：按系统当前时间自动记录。", reply)
        self.assertNotIn("还需补充：验收时间", reply)
        self.assertNotIn("acceptance_type、time", reply)
        self.assertNotIn("acceptance_type", result["options"])
        self.assertEqual(result["need_more"], [])  # 类型/时间均由系统带出，不再是缺口

    async def test_scope_fills_type_from_checklist_when_llm_leaves_blank(self):
        """🔴 用户没说验收类型时，scope 必须按 xlsx 真源（隐蔽工程举牌验收表）带出，
        不能把 acceptance_type 留在 missing_fields 里让模型反问「属于哪种验收型」。"""
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": 1, "confidence": 1.0,
                    "acceptance_type": "", "missing_fields": ["acceptance_type", "time"],
                    "ask_user": "请补充验收时间与类型"}

        original = scope.agent_llm_json.llm_json
        scope.agent_llm_json.llm_json = fake_json
        try:
            result = await scope.resolve_acceptance_scope(
                message="记录验收工作：复合地基静载试验",
                project=SimpleNamespace(eng_type="房建"),
            )
        finally:
            scope.agent_llm_json.llm_json = original

        sel = result.get("selected") or {}
        self.assertEqual(result["status"], "matched")
        self.assertEqual(sel.get("acceptance_type"), "隐蔽工程")
        self.assertNotIn("acceptance_type", result.get("missing_fields") or [])
        self.assertEqual(result.get("missing_fields"), [])
        self.assertNotIn("验收时间", result.get("ask_user") or "")

    async def test_project_scope_never_a_missing_field(self):
        """🔴 2026-12-10：project_scope（工程范围）无表单字段、与验收部位语义重叠，
        LLM 即使把它塞进 missing_fields 也必须被白名单拦下，绝不反问「工程范围」。"""
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": 1, "confidence": 1.0,
                    "missing_fields": ["project_scope", "participants"],
                    "ask_user": "请补充工程范围、参与人员。"}

        original = scope.agent_llm_json.llm_json
        scope.agent_llm_json.llm_json = fake_json
        try:
            result = await scope.resolve_acceptance_scope(
                message="记录验收工作：复合地基静载试验",
                project=SimpleNamespace(eng_type="房建"),
            )
        finally:
            scope.agent_llm_json.llm_json = original

        self.assertEqual(result["status"], "matched")
        missing = result.get("missing_fields") or []
        self.assertNotIn("project_scope", missing)
        self.assertIn("participants", missing)  # 项目没配默认人员时仍可问
        self.assertNotIn("工程范围", result.get("ask_user") or "")

    async def test_participants_filled_from_project_default(self):
        """🔴 2026-12-10：表单 6_10「验收单位及人员」kind=auto——项目档案配了
        acceptance_participants 默认值时服务端带出、从缺口移除，不再反问参与人员。"""
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": 1, "confidence": 1.0,
                    "missing_fields": ["participants", "result"],
                    "ask_user": "请补充参与人员、验收结果。"}

        original = scope.agent_llm_json.llm_json
        scope.agent_llm_json.llm_json = fake_json
        try:
            result = await scope.resolve_acceptance_scope(
                message="记录验收工作：复合地基静载试验",
                project=SimpleNamespace(
                    eng_type="房建",
                    acceptance_participants="监理 王五；施工 中铁十二局 张三、李四"),
            )
        finally:
            scope.agent_llm_json.llm_json = original

        sel = result.get("selected") or {}
        missing = result.get("missing_fields") or []
        self.assertEqual(result["status"], "matched")
        self.assertNotIn("participants", missing)
        self.assertIn("result", missing)
        self.assertEqual(sel.get("participants"), "监理 王五；施工 中铁十二局 张三、李四")
        self.assertNotIn("参与人员", result.get("ask_user") or "")


class TestAcceptanceMultilineReceipt(unittest.TestCase):
    """🔴 2026-12-09 线上回归：模型把①②③用「；」串进同一段不分行。"""

    def test_inline_numbered_is_not_multiline(self):
        from app.services.agent_runtime_v2 import acceptance_points_are_multiline

        inline = ("已核出「分层施工验收」的验收要点，请先逐项核对：① 核查分层厚度；"
                  "② 每层压实系数合格；③ 层厚、标高记录完整。本次验收类型请选……")
        self.assertFalse(acceptance_points_are_multiline(inline))

    def test_each_number_on_own_line_is_multiline(self):
        from app.services.agent_runtime_v2 import acceptance_points_are_multiline

        multiline = ("已核出该工序的验收要点，请逐项核对：\n"
                     "  ① 核查分层厚度；\n  ② 每层压实系数合格；\n  ③ 层厚、标高记录完整。")
        self.assertTrue(acceptance_points_are_multiline(multiline))

    def test_no_number_is_not_multiline(self):
        from app.services.agent_runtime_v2 import acceptance_points_are_multiline

        self.assertFalse(acceptance_points_are_multiline("请补充验收时间。"))


class TestAcceptanceAutoTime(unittest.TestCase):
    """🔴 2026-12-09：验收时间按系统当前时间自动记录，不作为用户缺口。"""

    def test_acceptance_missing_date_uses_now(self):
        from app.services.record_fields import event_date_for_proposal, now_local

        value, source = event_date_for_proposal({"content": "复合地基静载试验"}, "验收")
        self.assertEqual(value, now_local().date().isoformat())
        self.assertEqual(source, "system_current")

    def test_explicit_date_is_kept(self):
        from app.services.record_fields import event_date_for_proposal

        value, source = event_date_for_proposal(
            {"date": "2026-11-29", "date_source": "watermark"}, "验收")
        self.assertEqual(value, "2026-11-29")
        self.assertEqual(source, "watermark")

    def test_other_record_types_still_require_date(self):
        from app.services.record_fields import event_date_for_proposal

        value, source = event_date_for_proposal({"content": "旁站"}, "旁站")
        self.assertEqual(value, "")
        self.assertEqual(source, "agent")

    def test_prompt_forbids_asking_acceptance_time(self):
        from app.services.agent_runtime_prompt import _STATIC_SYSTEM_TEMPLATE

        self.assertIn("验收时间：按系统当前时间自动记录。", _STATIC_SYSTEM_TEMPLATE)
        self.assertNotIn("关键工序/部位/验收类型/时间等缺口", _STATIC_SYSTEM_TEMPLATE)


if __name__ == "__main__":
    unittest.main()
