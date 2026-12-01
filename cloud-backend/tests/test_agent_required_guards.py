# -*- coding: utf-8 -*-
"""2026-12-01「必填就是必填」两道宿主侧闸门的接线回归。

背景：并行写入者在 agent.py 顶部新增了 _wants_required_bypass /
_sounds_like_fabricated_conclusion，但当时全仓只有定义、没有任何调用点，
等于两道闸都没接上线。本测试锁住它们确实接在正确位置，同时断言词表
本身拦得住真实说法（不是只锁一个函数名）。

跑法：
  .venv/Scripts/python.exe -m pytest tests/test_agent_required_guards.py -q
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.routers import agent as agent_router


class RequiredGuardWiringTest(unittest.TestCase):
    def _source(self) -> str:
        return Path(agent_router.__file__).read_text(encoding="utf-8")

    def test_bypass_guard_is_wired_into_write_through(self):
        src = self._source()
        self.assertIn("and not _wants_required_bypass(message)", src)
        # 必须紧邻 write_through 计算处，不能只是文件中某处孤立出现
        i = src.index("write_through = (")
        j = src.index("_wants_required_bypass(message)", i)
        self.assertLess(j - i, 200, "闸门必须接在 write_through 计算处")

    def test_fabricated_conclusion_guard_is_wired_into_need_more_reply(self):
        src = self._source()
        self.assertIn(
            "elif (_model_answer and not _sounds_like_success(_model_answer)", src
        )
        i = src.index("elif (_model_answer and not _sounds_like_success(_model_answer)")
        j = src.index("_sounds_like_fabricated_conclusion(_model_answer)", i)
        self.assertLess(j - i, 200, "闸门必须接在 need_more 的模型接话分支")

    def test_bypass_word_list_covers_real_phrases(self):
        for phrase in ("跳过", "先留空", "留空处理", "直接创建", "先这样", "不做臆测填写"):
            with self.subTest(phrase=phrase):
                self.assertTrue(agent_router._wants_required_bypass(phrase))
        self.assertFalse(
            agent_router._wants_required_bypass("3号楼二层钢筋绑扎"),
            "真实字段值不得被当成绕过必填的说法",
        )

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
