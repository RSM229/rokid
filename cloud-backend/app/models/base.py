"""ORM 声明基类（schema kernel）。

独立于 app.db：models 只依赖本模块，db 只负责 engine/session。
app.db 继续 re-export Base，保持旧 import 兼容。
"""
from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
