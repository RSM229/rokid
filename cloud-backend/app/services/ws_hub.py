"""WebSocket 连接池与广播中心。

从 routers/ws.py 下沉；router 保留同一对象 alias，
测试/旧调用仍可通过 app.routers.ws 访问连接池。
"""
from __future__ import annotations

import json
import logging
from typing import Dict, Set

from fastapi import WebSocket
from sqlalchemy import select

from app.db import async_session
from app.models.user import User

logger = logging.getLogger(__name__)


# 连接池：user_id -> Set[WebSocket]
_user_connections: Dict[int, Set[WebSocket]] = {}

# 项目连接映射：project_id -> Set[user_id]（用于 broadcast_to_project）
_project_users: Dict[int, Set[int]] = {}


def _register_connection(user_id: int, project_id: int | None, ws: WebSocket) -> None:
    """注册连接到连接池"""
    if user_id not in _user_connections:
        _user_connections[user_id] = set()
    _user_connections[user_id].add(ws)
    if project_id is not None:
        # 一个用户同一时刻只有一个当前项目（user.project_id 为单值上下文），
        # 故先把它从其它项目的映射里摘掉，避免切换项目后仍收到旧项目推送。
        for pid in list(_project_users):
            if pid == project_id:
                continue
            stale = _project_users.get(pid)
            if stale is not None:
                stale.discard(user_id)
                if not stale:
                    _project_users.pop(pid, None)
        _project_users.setdefault(project_id, set()).add(user_id)


def _unregister_connection(user_id: int, project_id: int | None, ws: WebSocket) -> None:
    """从连接池移除连接"""
    conns = _user_connections.get(user_id)
    if conns:
        conns.discard(ws)
        if not conns:
            _user_connections.pop(user_id, None)
    # 该用户已无任何在线连接 → 从所有项目映射中摘除。
    # 原实现一律保留（注释称"可能还有其他连接"），但"是否还有连接"由
    # _user_connections 可直接判定：不摘除会让已下线/退出项目的人继续收到
    # broadcast_to_project 推送（跨项目信息泄露），且 _project_users 只增不减。
    if user_id not in _user_connections:
        for pid in list(_project_users):
            users = _project_users.get(pid)
            if users is None:
                continue
            users.discard(user_id)
            if not users:
                _project_users.pop(pid, None)


async def _send_ws(ws: WebSocket, message: dict) -> bool:
    """安全发送 WebSocket 消息，返回是否成功"""
    try:
        await ws.send_text(json.dumps(message, ensure_ascii=False))
        return True
    except Exception as exc:
        logger.debug(f"WebSocket 发送失败：{exc}")
        return False


async def broadcast_to_user(user_id: int, message: dict) -> int:
    """向指定用户的所有 WebSocket 连接推送消息

    Returns:
        成功推送的连接数
    """
    conns = _user_connections.get(user_id)
    if not conns:
        return 0
    success = 0
    dead: list[WebSocket] = []
    for ws in list(conns):
        if await _send_ws(ws, message):
            success += 1
        else:
            dead.append(ws)
    for ws in dead:
        conns.discard(ws)
    return success


async def broadcast_to_project(project_id: int, event_type: str, data: dict) -> int:
    """向项目内所有在线用户推送事件

    Args:
        project_id: 项目ID
        event_type: 事件类型
        data: 事件数据

    Returns:
        成功推送的连接数
    """
    user_ids = _project_users.get(project_id, set())
    if not user_ids:
        # 主动查询项目内所有用户并尝试推送（覆盖尚未建立 project_users 映射的场景）
        try:
            async with async_session() as db:
                result = await db.execute(
                    select(User.id).where(User.project_id == project_id, User.is_active.is_(True))
                )
                user_ids = set(result.scalars().all())
        except Exception as exc:
            logger.warning(f"查询项目用户失败：{exc}")
            return 0

    message = {
        "event": event_type,
        "project_id": project_id,
        "data": data,
    }
    success = 0
    for uid in list(user_ids):
        success += await broadcast_to_user(uid, message)
    return success
