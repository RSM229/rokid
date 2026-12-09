"""自定义验收条目存取与检索合并 —— 现场口述收录链路的后端服务。

分工
----
- ``load_custom_items``：读 active 条目（同步、缓存 60s，检索热路径不能每轮打 DB）。
- ``custom_candidates``：把 active 条目转成与内置清单同构的候选 dict，
  直接并进 ``search_acceptance_items`` 的 hits 池，词表/层级/rerank 全复用。
- ``save_draft``：no_match 时把口述工序+要点落 draft（不进检索池）。
- ``review``：web 后台审核 draft → active（下一缓存窗口生效）。

铁律
----
- draft 绝不进检索池（防口误污染），只存待审。
- 检索合并是**加分项不是断路点**：DB 不可用时静默返回空列表，
  验收链路退回纯内置清单，行为与本期改造前完全一致。
- 命中后落库的要点与内置条目同构（①②③逐条），回执无感知差异。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.acceptance_custom import AcceptanceCustomItem

logger = logging.getLogger(__name__)

_CACHE_TTL = 60.0
_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {"active": (0.0, [])}


def _invalidate_cache() -> None:
    _cache["active"] = (0.0, [])


async def load_custom_items(session: AsyncSession | None = None) -> list[dict[str, Any]]:
    """读全部 active 条目（跨项目 + 项目条目由检索层按 project_id 过滤）。

    ``session`` 可选：调用方（测试/请求内已有会话）可传入复用；
    不传时用全局 ``async_session``。缓存 60s TTL。
    """
    now = time.monotonic()
    ts, cached = _cache["active"]
    if cached and now - ts < _CACHE_TTL:
        return cached
    try:
        if session is not None:
            rows = await session.execute(
                select(AcceptanceCustomItem).where(
                    AcceptanceCustomItem.status == "active",
                    AcceptanceCustomItem.active.is_(True),
                ).order_by(AcceptanceCustomItem.id)
            )
            items = [row_to_item(r) for r in rows.scalars()]
        else:
            from app.db import async_session

            async with async_session() as sess:
                rows = await sess.execute(
                    select(AcceptanceCustomItem).where(
                        AcceptanceCustomItem.status == "active",
                        AcceptanceCustomItem.active.is_(True),
                    ).order_by(AcceptanceCustomItem.id)
                )
                items = [row_to_item(r) for r in rows.scalars()]
        _cache["active"] = (now, items)
        return items
    except Exception:  # noqa: BLE001 检索合并是加分项，DB 故障绝不阻断验收链路
        logger.warning("自定义验收条目加载失败，检索回退纯内置清单", exc_info=True)
        return cached or []


def row_to_item(row: AcceptanceCustomItem) -> dict[str, Any]:
    try:
        points = json.loads(row.points_json or "[]")
        if not isinstance(points, list):
            points = []
    except Exception:
        points = []
    points = [str(p).strip() for p in points if str(p).strip()]
    return {
        "id": row.id,
        "project_id": row.project_id,
        "key_process": str(row.key_process or "").strip(),
        "kind": str(row.kind or "").strip(),
        "acceptance_type": str(row.acceptance_type or "").strip(),
        "points": points,
        "unit": str(row.unit or "").strip(),
        "division": str(row.division or "").strip(),
        "source": "custom",
        "status": row.status,
    }


def custom_candidates(
    custom_items: list[dict[str, Any]],
    *,
    project_id: int | None,
    prefer_kind: str | None,
) -> list[dict[str, Any]]:
    """active 自定义条目 → 内置清单 hits 同构 dict（含词法得分）。

    project_id 过滤：全局（NULL）或等于当前项目才可见；
    prefer_kind 匹配时加权（与内置池 kind 偏好同思路）。
    """
    q_norm = _norm_text(None)  # 占位，词法得分在合并层统一算
    out: list[dict[str, Any]] = []
    for it in custom_items:
        if project_id is not None and it.get("project_id") not in (None, project_id):
            continue
        if prefer_kind and it.get("kind") and it.get("kind") != prefer_kind:
            continue
        points = list(it.get("points") or [])
        out.append({
            "kind": it.get("kind") or "",
            "no": "",
            "item": it.get("key_process") or "",
            "points": "\n".join(points),
            "div": it.get("division") or "",
            "unit": it.get("unit") or "",
            "custom_id": it.get("id"),
            "acceptance_type": it.get("acceptance_type") or "",
            "source": "custom",
            "score": 0.0,
        })
    return out


def _norm_text(text: Any) -> str:
    import re

    return re.sub(r"\s+", "", str(text or ""))


def score_custom_against_query(hit: dict[str, Any], query: str) -> float:
    """词法得分：工序名精确包含 > 首字包含 > 分部/要点重叠。0=不相关。"""
    q = _norm_text(query)
    proc = _norm_text(hit.get("item"))
    if not q or not proc:
        return 0.0
    if proc in q:
        return 1.0
    if q in proc:
        return 0.8
    div = _norm_text(hit.get("div"))
    if div and (div in q or q in div):
        return 0.6
    points_text = _norm_text("\n".join(str(hit.get("points") or "").split("\n")[:3]))
    overlap = sum(1 for ch in set(q) if ch in points_text) / max(len(set(q)), 1)
    if overlap > 0.6:
        return 0.4
    return 0.0


async def save_draft(
    session: AsyncSession,
    *,
    key_process: str,
    points: list[str],
    kind: str = "",
    acceptance_type: str = "",
    project_id: int | None = None,
    created_by: int | None = None,
    conversation_id: str | None = None,
    unit: str = "",
    division: str = "",
) -> int | None:
    """no_match 口述收录：落 draft 草稿，返回 id；失败返回 None（不阻断主流程）。"""
    proc = str(key_process or "").strip()[:200]
    pts = [str(p).strip() for p in (points or []) if str(p).strip()]
    if not proc or not pts:
        return None
    try:
        row = AcceptanceCustomItem(
            project_id=project_id,
            key_process=proc,
            kind=str(kind or "").strip()[:16],
            acceptance_type=str(acceptance_type or "").strip()[:64],
            points_json=json.dumps(pts, ensure_ascii=False),
            unit=str(unit or "").strip()[:120],
            division=str(division or "").strip()[:120],
            source="field",
            status="draft",
            created_by=created_by,
            origin_conversation_id=str(conversation_id or "")[:64] or None,
        )
        session.add(row)
        await session.flush()
        return row.id
    except Exception:  # noqa: BLE001 收录失败不影响建档主流程
        logger.warning("自定义验收条目草稿保存失败", exc_info=True)
        return None


async def review(
    session: AsyncSession,
    *,
    item_id: int,
    approve: bool,
    reviewed_by: int | None = None,
) -> bool:
    """审核 draft：approve=True → active（进检索池）；False → rejected。"""
    try:
        await session.execute(
            update(AcceptanceCustomItem)
            .where(
                AcceptanceCustomItem.id == item_id,
                AcceptanceCustomItem.status == "draft",
            )
            .values(
                status="active" if approve else "rejected",
                reviewed_by=reviewed_by,
                updated_at=datetime.now(),
            )
        )
        _invalidate_cache()
        return True
    except Exception:  # noqa: BLE001
        logger.warning("自定义验收条目审核失败 id=%s", item_id, exc_info=True)
        return False
