"""穗建通统一待办推送的业务挂接层（fire-and-forget）。

职责边界：
- ``szjt_sso_client``：HTTP 客户端（签名/待办 CRUD），失败抛异常。
- 本模块：业务动作 → 穗建通待办动作的翻译层。**绝不抛异常、绝不阻塞
  主请求**——挂接铁律沿用 task.py 现有通知扇出口径（通知失败不影响派单），
  并更进一步：穗建通 HTTP（超时 15s）放后台 task，派单请求零等待。

配置闸门口径（三级降级，全部静默）：
  1. ``szjt_todo_base_url`` 未配置 → 跳过（已知状态：待办中心地址未下发，
     非错误；上线手册「遗留 1」）
  2. assignee 无穗建通绑定（szjt_user_code / platform_user_id 都空）→ 跳过
     （用户没用穗建通登录过很正常，info 日志留痕，推送无意义——穗建通侧
     没有此人就收不到）
  3. 穗建通侧拒绝/网络失败 → warning 日志（幂等键=业务 id，可重试）

ORM 安全铁律：调用点传 ORM 对象（TaskAssignment/User），本层在**请求线程
内**立即快照纯数据再 spawn 后台协程——后台访问 ORM 对象会触发 detached
instance / lazy-load 崩溃（FastAPI 请求结束时 session 关闭）。

挂接图（task.py）：
    create_task   :199 → notify_todo_assigned(task, assignee)
    _finish_task  :104 → notify_todo_completed(task, assignee)   result=1
    respond_task  拒单 → notify_todo_rejected(task, user)        result=2
    reassign_task :575 → notify_todo_reassigned(task, old, new)  cancel+create
    cancel_task   :673 → notify_todo_cancelled(task, assignee)

businessType/businessId 口径（幂等键的本地侧真源）：
    businessType = "GDJL_TASK"（穗建通建议前缀 APPKEY_，AppKey 未下发，
    先用稳定常量；下发后如需对齐再改，幂等键不变即可）
    businessId   = task.id（TaskAssignment 主键，Long）
    taskCode     = "GDJL_TASK_V1"
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.config import settings
from app.models.task_assignment import TaskAssignment, TaskPriority
from app.models.user import User
from app.services.szjt_sso_client import (
    cancel_todo,
    complete_todo,
    create_todo,
    derive_user_code,
)

logger = logging.getLogger(__name__)

BUSINESS_TYPE = "GDJL_TASK"
TASK_CODE = "GDJL_TASK_V1"

# 本地中文优先级 → 穗建通数字优先级（1低/2中/3高/4紧急，文档 §5.1）
_PRIORITY_MAP = {
    TaskPriority.LOW.value: 1,
    TaskPriority.MEDIUM.value: 2,
    TaskPriority.HIGH.value: 3,
    TaskPriority.URGENT.value: 4,
}

# 后台 task 强引用池：防 GC 回收未完成的协程（asyncio 官方文档口径）
_pending: set[asyncio.Task[None]] = set()


def _snapshot_task(task: TaskAssignment) -> dict[str, Any]:
    """请求线程内快照任务纯数据（后台协程只碰这个 dict）。"""
    return {
        "id": task.id,
        "title": (task.title or "")[:64],
        "content": (task.description or "")[:500],
        "priority": task.priority,
        "deadline": (
            task.deadline.strftime("%Y-%m-%d %H:%M:%S") if task.deadline else ""
        ),
    }


def _snapshot_user(user: User | None) -> dict[str, Any] | None:
    if user is None:
        return None
    return {
        "user_id": user.id,
        "real_name": (user.real_name or "")[:32],
        "szjt_user_code": user.szjt_user_code,
        "platform_user_id": user.platform_user_id,
    }


def _todo_ready() -> bool:
    """待办通道就绪闸门：地址未配置是「已知未上线」，不刷 warning。"""
    if not (settings.szjt_todo_base_url or "").strip():
        logger.debug("szjt todo 基址未配置，跳过待办推送")
        return False
    return True


def _assignee_code(assignee: dict[str, Any] | None) -> str | None:
    """处理人 userCode 解析；无穗建通身份 → None（跳过推送，info 留痕）。"""
    if not assignee:
        return None
    try:
        return derive_user_code(
            assignee.get("szjt_user_code"), assignee.get("platform_user_id")
        )
    except Exception:
        logger.info(
            "用户 %s 未绑定穗建通（szjt_user_code/platform_user_id 均空），"
            "跳过待办推送",
            assignee.get("user_id"),
        )
        return None


def _spawn(coro) -> None:
    """后台执行 + 异常兜底：失败仅日志，绝不冒泡到业务请求。"""
    task = asyncio.create_task(coro)
    _pending.add(task)
    task.add_done_callback(_pending.discard)


def _guard(fn, *args, **kwargs) -> None:
    """公共挂接 API 的统一保险丝：同步段（快照/spawn）任何异常都吞掉。

    挂接铁律 = 现有通知口径「通知失败不影响派单」。快照段的失败（如
    ORM 属性访问异常）没有重试价值，warning 后静默返回。
    """
    try:
        fn(*args, **kwargs)
    except Exception:
        logger.warning("穗建通待办挂接异常（已吞，不影响业务）", exc_info=True)


# ============ 对外挂接点（同步、立即返回、绝不抛） ============


def notify_todo_assigned(task: TaskAssignment, assignee: User) -> None:
    """派单 → 给被派人建穗建通待办。"""
    _guard(_notify_todo_assigned, task, assignee)


def notify_todo_completed(task: TaskAssignment, assignee: User) -> None:
    """任务完成 → 关闭被派人的待办（result=1 通过）。"""
    _guard(_notify_todo_completed, task, assignee)


def notify_todo_rejected(task: TaskAssignment, assignee: User, reason: str = "") -> None:
    """拒单 → 关闭待办（result=2 驳回，与「完成」语义区分）。"""
    _guard(_notify_todo_rejected, task, assignee, reason)


def notify_todo_cancelled(task: TaskAssignment, assignee: User | None) -> None:
    """派单取消 → 取消被派人的待办。"""
    _guard(_notify_todo_cancelled, task, assignee)


def notify_todo_reassigned(
    task: TaskAssignment,
    old_assignee: User | None,
    new_assignee: User,
    reason: str = "",
) -> None:
    """转派 → 取消旧处理人待办 + 给新处理人建待办（两动作独立容错）。"""
    _guard(_notify_todo_reassigned, task, old_assignee, new_assignee, reason)


# ---- 内部实现（被 _guard 包裹） ----

def _notify_todo_assigned(task: TaskAssignment, assignee: User) -> None:
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    assignee_snapshot = _snapshot_user(assignee)
    if not assignee_snapshot:
        return
    _spawn(_push_create(snapshot, assignee_snapshot))


def _notify_todo_completed(task: TaskAssignment, assignee: User) -> None:
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    assignee_snapshot = _snapshot_user(assignee)
    if not assignee_snapshot:
        return
    _spawn(_push_complete(
        snapshot, assignee_snapshot,
        result=1,
        comment=f"任务已完成：{task.title}"[:200],
    ))


def _notify_todo_rejected(task: TaskAssignment, assignee: User, reason: str = "") -> None:
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    assignee_snapshot = _snapshot_user(assignee)
    if not assignee_snapshot:
        return
    _spawn(_push_complete(
        snapshot, assignee_snapshot,
        result=2,
        comment=(reason or f"被指派人拒单：{task.title}")[:200],
    ))


def _notify_todo_cancelled(task: TaskAssignment, assignee: User | None) -> None:
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    assignee_snapshot = _snapshot_user(assignee)
    if not assignee_snapshot:
        return
    _spawn(_push_cancel(snapshot, assignee_snapshot, remark=f"派单已取消：{task.title}"))


def _notify_todo_reassigned(
    task: TaskAssignment,
    old_assignee: User | None,
    new_assignee: User,
    reason: str = "",
) -> None:
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    old_snapshot = _snapshot_user(old_assignee)
    new_snapshot = _snapshot_user(new_assignee)
    if not new_snapshot:
        return
    if old_snapshot:
        _spawn(_push_cancel(
            snapshot, old_snapshot, remark=f"任务已转派：{reason}"[:200]
        ))
    _spawn(_push_create(snapshot, new_snapshot))


async def _push_create(task: dict[str, Any], assignee: dict[str, Any]) -> None:
    code = _assignee_code(assignee)
    if not code:
        return
    pc_url, mobile_url = await _resolve_jump_urls(task)
    try:
        body = await create_todo(
            task_code=TASK_CODE,
            task_title=task["title"],
            business_type=BUSINESS_TYPE,
            business_id=task["id"],
            assignee_code=code,
            assignee_name=assignee.get("real_name", ""),
            task_content=task["content"],
            priority=_PRIORITY_MAP.get(task["priority"], 2),
            end_time=task["deadline"],
            pc_url=pc_url,
            mobile_url=mobile_url,
        )
        logger.info(
            "穗建通待办已创建 task_id=%s assignee=%s todo_id=%s",
            task["id"], assignee.get("user_id"), (body.get("data") or {}).get("todoId"),
        )
    except Exception as exc:
        logger.warning(
            "穗建通待办创建失败（不影响业务，幂等可重推）task_id=%s: %s",
            task["id"], exc,
        )


async def _resolve_jump_urls(task: dict[str, Any]) -> tuple[str, str]:
    """待办跳转 URL 解析（后台协程内，可走慢路径）。

    优先级：
      1. 配置模板（SZJT_TODO_PC/MOBILE_URL_TPL，{task_id} 占位）—— 运维可控
      2. mobile 侧动态生成微信 URL Link（直达小程序 pages/todo/index?id=）——
         无模板时的生产默认（选型：URL Link 直达小程序）
      3. 都拿不到 → 空串，平台 fallbackInside=true 回退站内弹窗（文档 §5.1）
    """
    pc_tpl = (settings.szjt_todo_pc_url_tpl or "").strip()
    mobile_tpl = (settings.szjt_todo_mobile_url_tpl or "").strip()
    pc = pc_tpl.format(task_id=task["id"]) if pc_tpl else ""
    mobile = mobile_tpl.format(task_id=task["id"]) if mobile_tpl else ""
    if not mobile:
        try:
            from app.services.wechat_url_link import generate_url_link

            mobile = await generate_url_link(
                "pages/todo/index", f"id={task['id']}"
            )
        except Exception as exc:
            logger.debug("URL Link 生成失败（走平台兜底）：%s", exc)
    return pc, mobile


async def _push_complete(
    task: dict[str, Any], assignee: dict[str, Any], *, result: int, comment: str
) -> None:
    code = _assignee_code(assignee)
    if not code:
        return
    try:
        await complete_todo(
            business_type=BUSINESS_TYPE,
            business_id=task["id"],
            assignee_code=code,
            result=result,          # 1 通过 / 2 驳回（文档 §5.3）
            comment=comment[:200],
        )
        logger.info(
            "穗建通待办已关闭 task_id=%s result=%s", task["id"], result
        )
    except Exception as exc:
        logger.warning(
            "穗建通待办完成失败（不影响业务）task_id=%s: %s", task["id"], exc
        )


async def _push_cancel(task: dict[str, Any], assignee: dict[str, Any], remark: str) -> None:
    code = _assignee_code(assignee)
    if not code:
        return
    try:
        await cancel_todo(
            business_type=BUSINESS_TYPE,
            business_id=task["id"],
            assignee_code=code,
            remark=remark[:200],
        )
        logger.info("穗建通待办已取消 task_id=%s", task["id"])
    except Exception as exc:
        logger.warning(
            "穗建通待办取消失败（不影响业务）task_id=%s: %s", task["id"], exc
        )


# ============ 对外挂接点（同步、立即返回、绝不抛） ============


def notify_todo_assigned(task: TaskAssignment, assignee: User) -> None:
    """派单 → 给被派人建穗建通待办。"""
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    assignee_snapshot = _snapshot_user(assignee)
    if not assignee_snapshot:
        return
    _spawn(_push_create(snapshot, assignee_snapshot))


def notify_todo_completed(task: TaskAssignment, assignee: User) -> None:
    """任务完成 → 关闭被派人的待办（result=1 通过）。"""
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    assignee_snapshot = _snapshot_user(assignee)
    if not assignee_snapshot:
        return
    _spawn(_push_complete(
        snapshot, assignee_snapshot,
        result=1,
        comment=f"任务已完成：{task.title}"[:200],
    ))


def notify_todo_rejected(task: TaskAssignment, assignee: User, reason: str = "") -> None:
    """拒单 → 关闭待办（result=2 驳回，与「完成」语义区分）。"""
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    assignee_snapshot = _snapshot_user(assignee)
    if not assignee_snapshot:
        return
    _spawn(_push_complete(
        snapshot, assignee_snapshot,
        result=2,
        comment=(reason or f"被指派人拒单：{task.title}")[:200],
    ))


def notify_todo_cancelled(task: TaskAssignment, assignee: User | None) -> None:
    """派单取消 → 取消被派人的待办。"""
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    assignee_snapshot = _snapshot_user(assignee)
    if not assignee_snapshot:
        return
    _spawn(_push_cancel(snapshot, assignee_snapshot, remark=f"派单已取消：{task.title}"))


def notify_todo_reassigned(
    task: TaskAssignment,
    old_assignee: User | None,
    new_assignee: User,
    reason: str = "",
) -> None:
    """转派 → 取消旧处理人待办 + 给新处理人建待办（两动作独立容错）。"""
    if not _todo_ready():
        return
    snapshot = _snapshot_task(task)
    old_snapshot = _snapshot_user(old_assignee)
    new_snapshot = _snapshot_user(new_assignee)
    if not new_snapshot:
        return
    if old_snapshot:
        _spawn(_push_cancel(
            snapshot, old_snapshot, remark=f"任务已转派：{reason}"[:200]
        ))
    _spawn(_push_create(snapshot, new_snapshot))
