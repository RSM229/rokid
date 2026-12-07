"""日期解析 helper（从 agent_tools 拆出）。"""
from __future__ import annotations

from datetime import datetime
from typing import Any


def parse_date(value: Any) -> date | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%m-%d", "%m/%d"):
        try:
            parsed = datetime.strptime(raw, fmt).date()
            if fmt in ("%m-%d", "%m/%d"):
                parsed = parsed.replace(year=datetime.now().year)
            return parsed
        except ValueError:
            continue
    return None
