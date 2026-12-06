"""测试环境基线：SQLite 下建表/种子。

生产/MySQL 测试不走这里；只在 DATABASE_URL 为 sqlite 时初始化。
"""
from __future__ import annotations

import asyncio
import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def _sqlite_schema():
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("sqlite"):
        yield
        return
    from app.db import init_db

    asyncio.run(init_db())
    yield
