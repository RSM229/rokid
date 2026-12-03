
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.routers import agent as agent_router
from app.services import agent_tools


class RequiredGuardWiringTest(unittest.TestCase):
    def _source(self) -> str:
        return Path(agent_router.__file__).read_text(encoding="utf-8")

    def test_keyword_bypass_list_is_gone(self):
        src = self._source()
        self.assertNotIn("_BYPASS_HINTS", src)
        self.assertNotIn("_wants_required_bypass", src)
        self.assertFalse(hasattr(agent_router, "_wants_required_bypass"))

    def test_write_through_and_confirmation_read_model_turn(self):
        src = self._source()
        self.assertIn('turn.get("write_now")', src)
        self.assertIn('turn.get("confirmation")', src)
        i = src.index('turn.get("write_now")')

        self.assertIn('args["_write_through"] = bool(write_through)', src[i:])

    def test_fabricated_conclusion_guard_is_wired_into_need_more_reply(self):
        src = self._source()
        self.assertIn(
            "elif (_model_answer and not _sounds_like_success(_model_answer)", src
        )
        i = src.index("elif (_model_answer and not _sounds_like_success(_model_answer)")
        j = src.index("_sounds_like_fabricated_conclusion(_model_answer)", i)
        self.assertLess(j - i, 200, "闸门必须接在 need_more 的模型接话分支")

    def test_fabricated_conclusion_word_list_does_not_block_real_values(self):
        for phrase in ("同意验收", "符合验收条件", "验收合格，同意", "经检查合格"):
            with self.subTest(phrase=phrase):
                self.assertTrue(agent_router._sounds_like_fabricated_conclusion(phrase))
        for phrase in ("今天来了8个工人，天气晴", "3号楼二层钢筋绑扎", "C30混凝土"):
            with self.subTest(phrase=phrase):
                self.assertFalse(
                    agent_router._sounds_like_fabricated_conclusion(phrase),
                    "真实数值/现场描述不得被误拦",
                )


class _FakeDb:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    async def flush(self):
        return None

    async def commit(self):
        return None


def _context(message: str, turn: dict | None) -> agent_tools.ToolContext:
    return agent_tools.ToolContext(
        db=_FakeDb(),
        user=SimpleNamespace(id=4, username="tester", project_id=7,
                             has_permission=lambda _p: True),
        project_id=7,
        project=SimpleNamespace(
            name="沙盛四路等四条道路工程", construction_unit="总包A",
            owner_unit="建设单位A", supervision_unit="监理单位A",
            supervision_org="项目监理部",
        ),
        message=message,
        material="",
        turn=turn or {},
    )


def _draft(**overrides) -> dict:
    base = {
        "record_type": "验收",
        "record_date": "2026-10-27",
        "section": "大兴路",
        "location": "沙盛四路等4条道路工程",
        "weather": "多云 31℃",
        "work_content": "顶板钢筋模板验收",
    }
    base.update(overrides)
    return base


class RequiredFieldsCannotBeBypassedTest(unittest.TestCase):


    def _assert_still_asks(self, message: str, turn: dict):
        ctx = _context(message, turn)
        result = asyncio.run(agent_tools._create_work_record(ctx, _draft()))
        self.assertTrue(result.get("need_more"), result)
        self.assertFalse(result.get("ok"), result)
        self.assertFalse(any(r.__class__.__name__ == "WorkRecord" for r in ctx.db.rows))

    def test_control_turn_cannot_skip_required_fields(self):
        self._assert_still_asks(
            "跳过，先这样", {"kind": "control", "stop_optional": True},
        )

    def test_write_now_single_line_cannot_skip_required_fields(self):
        self._assert_still_asks(
            "直接创建", {"kind": "instruct", "write_now": True},
        )

    def test_leave_blank_wording_cannot_skip_required_fields(self):
        self._assert_still_asks(
            "其余栏位先留空，不做臆测填写", {"kind": "control", "stop_optional": True},
        )

    def test_write_through_flag_cannot_skip_required_fields(self):
        ctx = _context("写入正式记录", {"kind": "confirm", "write_now": True})
        result = asyncio.run(
            agent_tools._create_work_record(ctx, _draft(_write_through=True))
        )
        self.assertTrue(result.get("need_more"), result)
        self.assertFalse(result.get("ok"), result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
