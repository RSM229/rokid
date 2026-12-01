"""跨会话指代锚点回归：无结果卡时用项目规约 + 近期事项消解「那个问题」。

🔴 只暴露结构化元数据；top1_risk / work_content / matched_regulations 这类识别正文
按铁律只能内部判断，不得进模型可见的锚点文本（模型可能复述给用户）。
"""
import sys
import unittest
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.models.agent_draft import AgentProjectMemory  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.hazard import Hazard  # noqa: E402
from app.models.work_record import WorkRecord  # noqa: E402
from app.routers.agent import _reference_anchor_context  # noqa: E402


class ReferenceAnchorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(AgentProjectMemory.__table__.create)
            await conn.run_sync(Hazard.__table__.create)
            await conn.run_sync(WorkRecord.__table__.create)
            await conn.run_sync(Document.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_anchor_builds_candidates_from_metadata_only(self):
        async with self.session_factory() as db:
            db.add(AgentProjectMemory(
                project_id=1, content="3号楼临边防护整改须 48 小时闭环",
                active=True, status="active",
            ))
            db.add(Hazard(
                project_id=1, reporter_id=10, status="已闭环",
                section="3号楼二层", location="东侧临边",
                top1_risk="栏杆缺失，存在高处坠落风险",  # 识别正文：不得出现在锚点
                created_at=datetime(2026, 11, 30),
            ))
            db.add(WorkRecord(
                project_id=1, creator_id=10, record_type="巡视",
                section="3号楼二层", work_content="现场情况正常",  # 同上
                created_at=datetime(2026, 11, 29),
            ))
            await db.commit()

            hint, query = await _reference_anchor_context(
                db, 10, 1, [AgentProjectMemory(content="3号楼临边防护整改须 48 小时闭环")],
                "那个问题改好了吗",
            )
            self.assertIn("项目规约", hint)
            self.assertIn("隐患 #", hint)
            self.assertIn("工作记录 #", hint)
            self.assertIn("已闭环", hint)
            self.assertNotIn("高处坠落", hint)
            self.assertNotIn("现场情况正常", hint)
            self.assertTrue(query)

    async def test_no_reference_word_yields_no_anchor(self):
        async with self.session_factory() as db:
            hint, query = await _reference_anchor_context(db, 10, 1, [], "今天天气怎么样")
            self.assertEqual((hint, query), ("", ""))

    async def test_no_project_context_yields_no_anchor(self):
        async with self.session_factory() as db:
            hint, query = await _reference_anchor_context(db, 10, None, [], "那个问题改好了吗")
            self.assertEqual((hint, query), ("", ""))


if __name__ == "__main__":
    unittest.main()
