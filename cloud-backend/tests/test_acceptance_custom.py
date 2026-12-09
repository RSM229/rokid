"""自定义验收条目（现场口述收录）回归测试。

覆盖：
1. 模型：表结构、create_all 建表、draft 默认状态；
2. store：save_draft 落草稿 / review 转 active / draft 不进 load_custom_items；
3. 检索合并：active 条目并进 search_acceptance_items 候选池且带 source=custom；
   no_match 话术引导口述收录；
4. 词法得分：工序名精确包含 > 部分 > 无关 0 分。
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "test-secret")


class _SQLiteBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        import asyncio

        from sqlalchemy.ext.asyncio import create_async_engine

        from app.db import Base
        from app.models.acceptance_custom import AcceptanceCustomItem

        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[AcceptanceCustomItem.__table__],
            )
        from sqlalchemy.ext.asyncio import async_sessionmaker

        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)

        # 检索层缓存清零，避免跨用例污染
        from app.services import acceptance_custom_store

        acceptance_custom_store._invalidate_cache()
        self.addCleanup(acceptance_custom_store._invalidate_cache)

        # 🔴 检索层读的是模块级缓存快照（同步函数不能 await DB），
        # 测试必须显式把测试库数据预载进缓存，才能验证合并逻辑。
        async def _preload():
            async with self.Session() as session:
                await acceptance_custom_store.load_custom_items(session)

        await _preload()
        self._preload = _preload

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()


class TestModelAndStore(_SQLiteBase):
    async def test_save_draft_and_review_flow(self) -> None:
        from app.models.acceptance_custom import AcceptanceCustomItem
        from app.services import acceptance_custom_store

        async with self.Session() as session:
            draft_id = await acceptance_custom_store.save_draft(
                session,
                key_process="管沟回填砂验收",
                points=["① 回填砂分层厚度不大于300mm", "② 环刀法检测压实度"],
                kind="市政",
                acceptance_type="隐蔽工程",
                project_id=7,
                created_by=42,
                conversation_id="conv_test_1",
            )
            self.assertIsNotNone(draft_id)
            await session.commit()

        async with self.Session() as session:
            row = (
                await session.execute(
                    __import__("sqlalchemy").select(AcceptanceCustomItem)
                )
            ).scalar_one()
            self.assertEqual(row.status, "draft")
            self.assertEqual(row.key_process, "管沟回填砂验收")
            self.assertEqual(json.loads(row.points_json), [
                "① 回填砂分层厚度不大于300mm", "② 环刀法检测压实度",
            ])
            self.assertEqual(row.project_id, 7)
            self.assertEqual(row.source, "field")

        # draft 不进 active 池
        async with self.Session() as session:
            items = await acceptance_custom_store.load_custom_items(session)
        self.assertEqual(items, [])

        # 审核 → active，缓存失效后可加载
        async with self.Session() as session:
            ok = await acceptance_custom_store.review(session, item_id=draft_id, approve=True, reviewed_by=1)
            self.assertTrue(ok)
            await session.commit()
        async with self.Session() as session:
            items = await acceptance_custom_store.load_custom_items(session)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["key_process"], "管沟回填砂验收")
        self.assertEqual(items[0]["source"], "custom")
        self.assertEqual(items[0]["points"][0], "① 回填砂分层厚度不大于300mm")

    async def test_invalid_draft_rejected(self) -> None:
        from app.services import acceptance_custom_store

        async with self.Session() as session:
            self.assertIsNone(await acceptance_custom_store.save_draft(session, key_process="", points=["x"]))
            self.assertIsNone(await acceptance_custom_store.save_draft(session, key_process="工序", points=[]))


class TestSearchMerge(_SQLiteBase):
    async def test_active_custom_item_merged_into_candidates(self) -> None:
        from app.services import acceptance_custom_store

        async with self.Session() as session:
            await acceptance_custom_store.save_draft(
                session,
                key_process="管沟回填砂验收",
                points=["① 回填砂分层厚度不大于300mm", "② 环刀法检测压实度"],
                kind="市政",
            )
            await session.commit()
            # 直接造 active（跳过 review 的 draft-only 约束，测检索合并）
            from sqlalchemy import update

            from app.models.acceptance_custom import AcceptanceCustomItem

            await session.execute(update(AcceptanceCustomItem).values(status="active"))
            await session.commit()

        await self._preload()  # active 数据预载进检索层缓存

        from app.services.agent_acceptance_scope import search_acceptance_items

        result = search_acceptance_items("管沟回填砂验收", prefer_kind="市政", limit=6)
        items = result.get("items") or []
        custom_hits = [x for x in items if x.get("source") == "custom"]
        self.assertTrue(custom_hits, f"自定义条目应并入候选池: {items}")
        self.assertEqual(custom_hits[0]["key_process"], "管沟回填砂验收")
        self.assertEqual(custom_hits[0]["source_id"], "acceptance_custom:1")
        self.assertIn("回填砂分层厚度", "\n".join(custom_hits[0]["check_points"]))
        # 内置清单同池共存（市政回填相关条目仍在）
        builtin_hits = [x for x in items if x.get("source") != "custom"]
        self.assertTrue(builtin_hits)

    async def test_project_isolation(self) -> None:
        from app.services import acceptance_custom_store

        async with self.Session() as session:
            await acceptance_custom_store.save_draft(
                session, key_process="工序A", points=["① a"], project_id=99,
            )
            await session.commit()
            from sqlalchemy import update

            from app.models.acceptance_custom import AcceptanceCustomItem

            await session.execute(update(AcceptanceCustomItem).values(status="active"))
            await session.commit()
        await self._preload()

        candidates = acceptance_custom_store.custom_candidates(
            await acceptance_custom_store.load_custom_items(self.Session() if False else None) if False else [],
            project_id=1, prefer_kind=None,
        )
        # 直接从缓存快照构造，隔离性只看 custom_candidates 的过滤逻辑
        cached = acceptance_custom_store._cache["active"][1]
        candidates = acceptance_custom_store.custom_candidates(
            cached, project_id=1, prefer_kind=None,
        )
        self.assertEqual(candidates, [], "非本项目条目不得可见")

    async def test_score_custom(self) -> None:
        from app.services.acceptance_custom_store import score_custom_against_query

        hit = {"item": "管沟回填砂验收", "div": "市政给排水", "points": "① x\n② y"}
        self.assertEqual(score_custom_against_query(hit, "记录管沟回填砂验收"), 1.0)
        self.assertGreater(score_custom_against_query(hit, "管沟回填"), 0.5)
        self.assertEqual(score_custom_against_query(hit, "钢结构焊接"), 0.0)

    async def test_no_match_ask_mentions_field_intake(self) -> None:
        # no_match 话术在 resolve_acceptance_scope 的异步路径里（含口述收录引导）。
        # 语义兜底对乱写字符串也会返回邻居，所以这里 mock 检索为空，
        # 只测「候选为空 → no_match + 口述收录引导」这条确定性分支。
        from app.services import agent_acceptance_scope as aas

        def _empty_search(*a, **k):
            return {"ok": False, "items": [], "query": "", "prefer_kind": None,
                    "branch_hints": []}

        orig_search = aas.search_acceptance_items
        aas.search_acceptance_items = _empty_search
        try:
            result = await aas.resolve_acceptance_scope(message="完全不存在工序xyzq")
        finally:
            aas.search_acceptance_items = orig_search
        self.assertEqual(result.get("status"), "no_match")
        self.assertIn("口述", str(result.get("ask_user") or ""))


if __name__ == "__main__":
    unittest.main()
