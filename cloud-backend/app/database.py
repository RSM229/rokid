"""数据库运行时 kernel：engine / session / Base。

models 只依赖 models.base；seeds 只依赖 database；
app.db 只负责初始化编排与 re-export，避免 init_db -> seeds -> db 的环。
"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.models.base import Base


engine_options = {
    "echo": settings.database_echo,
    # SSH tunnel or MySQL may silently drop idle connections. Check a pooled
    # connection before handing it to a request instead of failing the request.
    "pool_pre_ping": True,
}
if settings.database_url.startswith("mysql+aiomysql:"):
    engine_options["pool_recycle"] = 300
    engine_options["pool_timeout"] = 30
    # 6 worker × 20 = 120 < MySQL 151；避免单 worker 16 并发 Agent 撞 15 连接上限。
    engine_options["pool_size"] = 10
    engine_options["max_overflow"] = 10
engine = create_async_engine(settings.database_url, **engine_options)
async_session = async_sessionmaker(engine, expire_on_commit=False)


__all__ = ["Base", "AsyncSession", "async_session", "engine"]
