"""WebSocket 实时推送路由 - 多端实时同步

作者: cloud-backend
创建日期: 2026-07-18

实现：
- WS /api/ws/{user_id} - WebSocket 连接，JWT 鉴权（query 参数 token）
- 维护 Dict[int, Set[WebSocket]] 连接池
- 提供 broadcast_to_user / broadcast_to_project 工具函数
- 服务端主动 ping + 超时断开（心跳保活）
"""
import asyncio
import json
import logging
import time
from typing import Dict, Set

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query
from sqlalchemy import select

from app.db import async_session
from app.models.user import User

logger = logging.getLogger(__name__)

from app.services.ws_hub import (
    _project_users,
    _register_connection,
    _send_ws,
    _unregister_connection,
    _user_connections,
    broadcast_to_project,
    broadcast_to_user,
)

router = APIRouter()

# 心跳配置
PING_INTERVAL = 30  # 每 30 秒发送一次 ping
PING_TIMEOUT = 90   # 90 秒未收到任何消息则断开（允许 3 次漏检）




@router.websocket("/{user_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    user_id: int,
    token: str = Query(...),
):
    """WebSocket 连接，JWT 鉴权（query 参数 token）

    连接 URL: /api/ws/{user_id}?token=<JWT>

    鉴权流程：
    1. 从 query 参数读取 token
    2. 解码 JWT 并校验 sub（用户ID）与连接的 user_id 一致
    3. 接受连接并注册到连接池
    """
    # JWT 鉴权
    from app.routers.auth import decode_access_token, get_user_from_token
    try:
        async with async_session() as db:
            user = await get_user_from_token(token, db)
    except Exception as exc:
        logger.info(f"WebSocket 鉴权失败：{exc}")
        await websocket.close(code=4401)
        return

    # 校验连接的 user_id 与 token 中的用户一致
    if user.id != user_id:
        logger.info(f"WebSocket user_id 不匹配：token={user.id}, path={user_id}")
        await websocket.close(code=4403)
        return

    await websocket.accept()
    _register_connection(user.id, user.project_id, websocket)
    logger.info(f"WebSocket 已连接：user#{user.id}, project={user.project_id}")

    # 发送欢迎消息
    await _send_ws(websocket, {
        "event": "connected",
        "data": {"user_id": user.id, "message": "WebSocket 连接已建立"},
    })

    # 心跳保活：服务端定时 ping + 超时断开
    async def _heartbeat_loop():
        """定时发送 ping，检测客户端存活"""
        while True:
            await asyncio.sleep(PING_INTERVAL)
            try:
                await websocket.send_json({"event": "ping", "data": {"ts": time.time()}})
            except Exception:
                break

    heartbeat_task = asyncio.create_task(_heartbeat_loop())
    last_msg_time = time.time()

    try:
        while True:
            # 设置超时：超过 PING_TIMEOUT 未收到任何消息则断开
            text = await asyncio.wait_for(
                websocket.receive_text(),
                timeout=PING_TIMEOUT,
            )
            last_msg_time = time.time()
            # 处理客户端消息（心跳回包或业务消息）
            try:
                msg = json.loads(text)
                if msg.get("type") == "ping":
                    await _send_ws(websocket, {"event": "pong", "data": {}})
                elif msg.get("type") == "pong":
                    # 客户端回复了服务端 ping，确认存活
                    pass
            except (json.JSONDecodeError, TypeError):
                pass
    except asyncio.TimeoutError:
        logger.info(f"WebSocket 心跳超时断开：user#{user.id}（{PING_TIMEOUT}s 无消息）")
        try:
            await websocket.close(code=4408, reason="heartbeat timeout")
        except Exception:
            pass
    except WebSocketDisconnect:
        logger.info(f"WebSocket 断开：user#{user.id}")
    except Exception as exc:
        logger.info(f"WebSocket 异常断开：user#{user.id}, {exc}")
    finally:
        heartbeat_task.cancel()
        _unregister_connection(user.id, user.project_id, websocket)
