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
    """🔴 2026-12-10 路线A：用户原话工序名优先级交给 LLM（prompt 规则 4），
    服务端不再做精确锁定。这里锁定的是 prompt 指令本身存在且表述正确。
    """

    def test_resolve_prompt_carries_priority_rules(self):
        import inspect

        from app.services import agent_acceptance_scope as scope

        source = inspect.getsource(scope.resolve_acceptance_scope)
        # 规则4：用户原话工序名优先于项目工程类型
        self.assertIn("工序名是第一优先级证据", source)
        self.assertIn("不得据此改选其他工序或判 ambiguous", source)
        # 规则5：时间/类型/人员不当缺口
        self.assertIn("不属于用户缺口", source)
        # 缺口词表收窄为 4 项（类型/时间/人员不进 missing_fields）
        self.assertIn("key_process,acceptance_target,result,evidence", source)

    def test_no_server_side_lock_functions_remain(self):
        from app.services import agent_acceptance_scope as scope

        self.assertFalse(hasattr(scope, "_exact_process_hit"))
        self.assertFalse(hasattr(scope, "_ask_from_missing"))


class TestLlmDecisionPassthrough(unittest.IsolatedAsyncioTestCase):
    """🔴 2026-12-10 路线A（用户指令：不要兜底）：resolve 结果以 LLM 输出为准，
    服务端不得覆盖——LLM 判 ambiguous 就保持 ambiguous（双保险已拆），
    acceptance_type 留空就留空（类型默认已拆）。
    """

    async def test_ambiguous_stays_ambiguous_without_server_lock(self):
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
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["selected"])
        self.assertEqual(result["ask_user"], "请确认工序")

    async def test_llm_type_passes_through_untouched(self):
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": 1, "confidence": 1.0,
                    "acceptance_type": "检验批", "missing_fields": [],
                    "ask_user": ""}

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
        # LLM 说检验批就是检验批，服务端不再改写为「隐蔽工程」
        self.assertEqual(sel.get("acceptance_type"), "检验批")
        self.assertEqual(result.get("ask_user"), "")

    async def test_llm_participants_kept_without_project_default(self):
        """参与人员留空就留空——项目默认带出已移到写入层，resolve 不再填。"""
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": 1, "confidence": 1.0,
                    "acceptance_type": "隐蔽工程", "participants": "",
                    "missing_fields": [], "ask_user": ""}

        original = scope.agent_llm_json.llm_json
        scope.agent_llm_json.llm_json = fake_json
        try:
            result = await scope.resolve_acceptance_scope(
                message="记录验收工作：复合地基静载试验",
                project=SimpleNamespace(
                    eng_type="房建",
                    acceptance_participants="监理 王五；施工 中铁十二局 张三、李四",
                ),
            )
        finally:
            scope.agent_llm_json.llm_json = original
        sel = result.get("selected") or {}
        self.assertIsNone(sel.get("participants"))


class TestAcceptancePresentation(unittest.IsolatedAsyncioTestCase):
    """🔴 2026-12-10 路线A（用户指令：不要兜底）：回执由模型组织，
    工具层只透传 LLM 判断，不再拼装「面向用户的回执」服务端模板。
    """

    async def test_scope_tool_reply_transmits_llm_output(self):
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope
        from app.services import agent_tools_read as tr
        from app.services.agent_tool_base import ToolContext

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": 1, "confidence": 1.0,
                    "acceptance_type": "检验批", "missing_fields": ["acceptance_target"],
                    "ask_user": "请补充验收部位。"}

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
        self.assertIn("验收要点", reply)
        # LLM 判断原样透传：类型=检验批、追问=验收部位
        self.assertIn("检验批", reply)
        self.assertIn("请补充验收部位。", reply)
        # 服务端拼装的「面向用户回执」模板已拆，不再出现这些写死句子
        self.assertNotIn("面向用户的回执", reply)
        self.assertNotIn("验收时间：按系统当前时间自动记录。", reply)
        self.assertNotIn("按项目默认配置自动填入", reply)
        self.assertEqual(result["need_more"], ["acceptance_target"])

    async def test_scope_ambiguous_uses_llm_ask_user(self):
        from types import SimpleNamespace

        from app.services import agent_acceptance_scope as scope
        from app.services import agent_tools_read as tr
        from app.services.agent_tool_base import ToolContext

        async def fake_json(*_args, **_kwargs):
            return {"selected_index": None, "confidence": 0.3,
                    "ask_user": "本次验收的是哪个工序？"}

        original = scope.agent_llm_json.llm_json
        scope.agent_llm_json.llm_json = fake_json
        try:
            result = await tr.resolve_acceptance_scope(
                ToolContext(db=None, user=None, project=SimpleNamespace(eng_type="市政"),
                            message="记录验收工作"),
                {"message": "记录验收工作"})
        finally:
            scope.agent_llm_json.llm_json = original

        self.assertIn("本次验收的是哪个工序？", result["reply"])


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
        from app.services.record_fields import event_date_for_proposal, now_local

        # e0538ef：全部工作记录时间按系统当前时间自动补齐（旁站不再返回空）
        value, source = event_date_for_proposal({"content": "旁站"}, "旁站")
        self.assertEqual(value, now_local().date().isoformat())
        self.assertEqual(source, "system_current")

    def test_prompt_forbids_asking_acceptance_time(self):
        from app.services.agent_runtime_prompt import _STATIC_SYSTEM_TEMPLATE

        self.assertIn("验收时间：按系统当前时间自动记录。", _STATIC_SYSTEM_TEMPLATE)
        self.assertNotIn("关键工序/部位/验收类型/时间等缺口", _STATIC_SYSTEM_TEMPLATE)


if __name__ == "__main__":
    unittest.main()
