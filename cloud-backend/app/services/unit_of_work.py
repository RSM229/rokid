"""请求级事务边界（Unit of Work）。

约定：
- 一个命令 = 一个 UoW；
- UoW 是唯一 commit 点；
- 外部副作用（通知/WebSocket/缓存失效）走 after_commit，禁止在 commit 前发出；
- 异常一律 rollback，半写状态不得离开请求。
"""
from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

AfterCommit = Callable[[], Awaitable[None] | None]


class UnitOfWork:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._committed = False
        self._rolled_back = False
        self._after_commit: list[AfterCommit] = []

    async def __aenter__(self) -> "UnitOfWork":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            await self.rollback()
        elif not self._committed and not self._rolled_back:
            # 未显式 commit 的写事务不得静默留下半写状态。
            await self.rollback()
        return False

    def after_commit(self, callback: AfterCommit) -> None:
        """注册 commit 成功后的副作用。回调失败只记日志，不回滚已提交事务。"""
        self._after_commit.append(callback)

    async def flush(self) -> None:
        await self.session.flush()

    async def commit(self) -> None:
        if self._committed:
            return
        if self._rolled_back:
            raise RuntimeError("UnitOfWork 已回滚，不能再 commit")
        await self.session.commit()
        self._committed = True
        await self._run_after_commit()

    async def rollback(self) -> None:
        if self._rolled_back or self._committed:
            return
        await self.session.rollback()
        self._rolled_back = True
        self._after_commit.clear()

    async def _run_after_commit(self) -> None:
        for callback in self._after_commit:
            try:
                result = callback()
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001
                logger.exception("after_commit 回调失败")


async def transaction(session: AsyncSession) -> UnitOfWork:
    """便捷入口；调用方仍需显式 await uow.commit()。"""
    return UnitOfWork(session)
