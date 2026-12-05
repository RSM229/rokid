"""测试包入口：默认把 DATABASE_URL 指向临时 SQLite，禁止误连生产库。

如确需真实库（不推荐），显式设置 GDJL_ALLOW_REAL_DB_TEST=1。
"""
import os
import tempfile
from pathlib import Path

if not os.getenv("GDJL_ALLOW_REAL_DB_TEST"):
    _dir = tempfile.mkdtemp(prefix="gdjl_tests_")
    os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + str(
        Path(_dir) / "test.db"
    ).replace("\\", "/")
