"""穗建通待办挂接层测试（szjt_todo_hook）：不真实外呼。

核心验证点：
1. fire-and-forget：挂接函数同步返回，HTTP 在后台 task 里跑
2. 三级降级：todo 地址未配置→跳过；assignee 无绑定→跳过；失败仅日志
3. ORM 快照：后台协程只碰 dict，不碰 ORM 对象（session 关闭后不炸）
4. 幂等键口径：businessType=GDJL_TASK / businessId=task.id
5. 中文优先级 → 穗建通 1-4 数字
"""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from app.config import settings
from app.models.task_assignment import TaskAssignment, TaskPriority
from app.models.user import User, UserRole
from app.services import szjt_todo_hook as hook


def _task(**kw) -> TaskAssignment:
    defaults = dict(
        id=101,
        title="X2 沟槽开挖旁站",
        description="大兴路箱涵旁站监督",
        priority=TaskPriority.HIGH.value,
    )
    defaults.update(kw)
    return TaskAssignment(**defaults)


def _user(**kw) -> User:
    defaults = dict(
        id=7,
        username="sz_1461",
        real_name="李四",
        role=UserRole.INSPECTOR.value,
        szjt_user_code="UC1461613321869462235",
        platform_user_id="1461613321869462235",
    )
    defaults.update(kw)
    return User(**defaults)


async def _drain() -> None:
    """等后台 task 全部跑完（fire-and-forget 的测试口径）。"""
    pending = list(hook._pending)
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


class TodoHookTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # 每条用例独立事件循环环境下清空 pending 池
        hook._pending.clear()

    async def test_create_task_pushes_todo_in_background(self):
        """派单 → 后台调 create_todo，参数按文档口径映射。"""
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(hook, "create_todo", return_value={"code": 0, "data": {"todoId": 9}}) as m:
            hook.notify_todo_assigned(_task(), _user())  # 同步立即返回
            await _drain()
        m.assert_awaited_once()
        kwargs = m.await_args.kwargs
        self.assertEqual(kwargs["business_type"], "GDJL_TASK")     # 幂等键口径
        self.assertEqual(kwargs["business_id"], 101)
        self.assertEqual(kwargs["assignee_code"], "UC1461613321869462235")
        self.assertEqual(kwargs["assignee_name"], "李四")
        self.assertEqual(kwargs["priority"], 3)                     # 高 → 3
        self.assertEqual(kwargs["task_code"], "GDJL_TASK_V1")

    async def test_unbound_assignee_skips_push(self):
        """被派人未绑定穗建通（两字段都空）→ 静默跳过，无 HTTP 调用。"""
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(hook, "create_todo") as m:
            hook.notify_todo_assigned(
                _task(),
                _user(szjt_user_code=None, platform_user_id=None),
            )
            await _drain()
        m.assert_not_awaited()

    async def test_todo_base_not_configured_skips(self):
        """SZJT_TODO_BASE_URL 未配置 → 全链路跳过（已知状态非错误）。"""
        with patch.object(settings, "szjt_todo_base_url", ""), \
             patch.object(hook, "create_todo") as m:
            hook.notify_todo_assigned(_task(), _user())
            await _drain()
        m.assert_not_awaited()

    async def test_push_failure_never_raises(self):
        """穗建通侧抛异常 → 后台吞掉，业务无感（挂接铁律）。"""
        from app.services.szjt_sso_client import SzjtExchangeError
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(hook, "create_todo", side_effect=SzjtExchangeError("平台 429 限流")):
            hook.notify_todo_assigned(_task(), _user())  # 不抛
            results = await asyncio.gather(*list(hook._pending), return_exceptions=True)
        for r in results:
            self.assertIsNone(r)  # 后台协程自身已 catch，不产生异常

    async def test_complete_maps_result_1(self):
        """任务完成 → complete_todo result=1（通过）。"""
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(hook, "complete_todo", return_value={"code": 0}) as m:
            hook.notify_todo_completed(_task(), _user())
            await _drain()
        m.assert_awaited_once()
        self.assertEqual(m.await_args.kwargs["result"], 1)

    async def test_reject_maps_result_2(self):
        """拒单 → complete_todo result=2（驳回），comment 带拒单原因。"""
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(hook, "complete_todo", return_value={"code": 0}) as m:
            hook.notify_todo_rejected(_task(), _user(), reason="今日人力不足")
            await _drain()
        m.assert_awaited_once()
        self.assertEqual(m.await_args.kwargs["result"], 2)
        self.assertIn("今日人力不足", m.await_args.kwargs["comment"])

    async def test_reassign_cancels_old_and_creates_new(self):
        """转派：旧处理人 cancel + 新处理人 create，两动作独立。"""
        old, new = _user(), _user(id=8, real_name="王五", platform_user_id="999", szjt_user_code="UC999")
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(hook, "cancel_todo", return_value={"code": 0}) as m_cancel, \
             patch.object(hook, "create_todo", return_value={"code": 0}) as m_create:
            hook.notify_todo_reassigned(_task(), old, new, reason="现场调度")
            await _drain()
        m_cancel.assert_awaited_once()
        self.assertEqual(m_cancel.await_args.kwargs["assignee_code"], "UC1461613321869462235")
        m_create.assert_awaited_once()
        self.assertEqual(m_create.await_args.kwargs["assignee_code"], "UC999")

    async def test_reassign_old_unbound_still_creates_for_new(self):
        """旧处理人无绑定 → 只跳过 cancel，新处理人照建（独立容错）。"""
        old = _user(szjt_user_code=None, platform_user_id=None)
        new = _user(id=8, platform_user_id="999", szjt_user_code="UC999")
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(hook, "cancel_todo") as m_cancel, \
             patch.object(hook, "create_todo", return_value={"code": 0}) as m_create:
            hook.notify_todo_reassigned(_task(), old, new)
            await _drain()
        m_cancel.assert_not_awaited()
        m_create.assert_awaited_once()

    async def test_jump_url_template_applied(self):
        """配置了跳转模板 → pcUrl/mobileUrl 按 {task_id} 占位渲染（模板优先于 URL Link）。"""
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(settings, "szjt_todo_pc_url_tpl", "https://h5.example.com/szjt/task/{task_id}"), \
             patch.object(settings, "szjt_todo_mobile_url_tpl", "https://h5.example.com/szjt/task/{task_id}"), \
             patch.object(hook, "create_todo", return_value={"code": 0}) as m, \
             patch("app.services.wechat_url_link.generate_url_link", return_value="https://wxaurl.cn/SHOULD_NOT_CALL") as m_link:
            hook.notify_todo_assigned(_task(id=55), _user())
            await _drain()
        self.assertEqual(
            m.await_args.kwargs["pc_url"],
            "https://h5.example.com/szjt/task/55",
        )
        m_link.assert_not_awaited()  # 模板命中 → 不走微信 URL Link

    async def test_no_template_generates_wechat_url_link(self):
        """未配模板 → 后台动态生成微信 URL Link 直达小程序（生产默认路径）。"""
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(settings, "szjt_todo_pc_url_tpl", ""), \
             patch.object(settings, "szjt_todo_mobile_url_tpl", ""), \
             patch("app.services.wechat_url_link.generate_url_link",
                   return_value="https://wxaurl.cn/abc123") as m_link, \
             patch.object(hook, "create_todo", return_value={"code": 0}) as m:
            hook.notify_todo_assigned(_task(id=77), _user())
            await _drain()
        m_link.assert_awaited_once_with("pages/todo/index", "id=77")
        self.assertEqual(m.await_args.kwargs["mobile_url"], "https://wxaurl.cn/abc123")

    async def test_url_link_failure_falls_back_to_empty(self):
        """URL Link 生成失败（凭证未配/小程序未发布）→ mobile_url 空串，
        平台 fallbackInside=true 站内弹窗兜底，待办仍可建。"""
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(settings, "szjt_todo_pc_url_tpl", ""), \
             patch.object(settings, "szjt_todo_mobile_url_tpl", ""), \
             patch("app.services.wechat_url_link.generate_url_link", return_value="") as m_link, \
             patch.object(hook, "create_todo", return_value={"code": 0}) as m:
            hook.notify_todo_assigned(_task(), _user())
            await _drain()
        m_link.assert_awaited_once()
        self.assertEqual(m.await_args.kwargs["mobile_url"], "")

    async def test_priority_mapping_all_levels(self):
        """中文优先级 → 穗建通 1/2/3/4 全档位。"""
        cases = [
            (TaskPriority.LOW.value, 1),
            (TaskPriority.MEDIUM.value, 2),
            (TaskPriority.HIGH.value, 3),
            (TaskPriority.URGENT.value, 4),
        ]
        for local, szjt_num in cases:
            with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
                 patch.object(hook, "create_todo", return_value={"code": 0}) as m:
                hook.notify_todo_assigned(_task(priority=local), _user())
                await _drain()
            self.assertEqual(m.await_args.kwargs["priority"], szjt_num, local)

    async def test_deadline_formatted_for_szjt(self):
        """deadline → endTime yyyy-MM-dd HH:mm:ss（文档 §5.1）。"""
        from datetime import datetime
        with patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
             patch.object(hook, "create_todo", return_value={"code": 0}) as m:
            hook.notify_todo_assigned(
                _task(deadline=datetime(2026, 12, 1, 18, 0, 0)), _user()
            )
            await _drain()
        self.assertEqual(m.await_args.kwargs["end_time"], "2026-12-01 18:00:00")


if __name__ == "__main__":
    unittest.main()
