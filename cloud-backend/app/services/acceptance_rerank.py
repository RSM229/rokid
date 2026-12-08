"""④ LLM rerank 仲裁（2026-12-08）。

词表路径空手、语义兜底命中的场景里，纯余弦分数容易词面撞车
（实测：「渗水了涂了层膜」0.609 命中「隔淋（渗水）层」，正确答案
「涂料防水层及细部处理工序验收」排第 5、只差 0.034）。本模块把
**三源合并候选池**交给 deepseek 精选，实测 4/4 案例合理。

设计约束：
- 候选池三源齐全缺一不可：``search()`` 打分（分词通道）、词表选条
  （单字关键词如「桩」）、向量 top-N（≥ semantic_fallback.min_score）。
- 提示词必须说明「工序名尾缀『验收/记录』是表格栏目名」——对口语
  描述的判定影响实测很大（「刷了遍防水胶」「打了一根桩」）。
- ``thinking=False``：实测 2.6~2.9s（开思考 7~10s 不可进实时链路）。
- 三态返回：picked（采纳）/ discarded（LLM 主动弃选 → 走引导）/
  skipped（开关关/无候选/网关异常 → 调用方沿用现有兜底，安全默认）。
- 任何异常都不抛出主链路（与 acceptance_semantic 同款降级纪律）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional

from app.services.match_config import RERANK_CFG, SEMANTIC_FALLBACK

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "你是工程监理要点匹配的 reranker。监理员用口语描述现场正在做的施工或"
    "验收活动（如「刷了遍防水胶」就是在做防水涂料施工），候选是监理要点表"
    "里的关键工序——工序名尾缀的「验收/记录」是表格栏目名，不代表活动性质，"
    "别因此排除。从候选里选与用户描述的施工活动最贴合的一条；没有贴合的就"
    '返回 null。只输出 JSON：{"pick": 序号或null, "reason": "一句话理由"}'
)

_POINTS_BRIEF_LEN = 60


def _brief(points: Any, n: int = _POINTS_BRIEF_LEN) -> str:
    return str(points or "").replace("\n", " ")[:n]


def kw_pool_entry(text: str) -> Optional[dict[str, Any]]:
    """词表选条（与 match_points_by_text 同源，经 kw_best_entry）。"""
    from app.services.acceptance_ask_together import kw_best_entry

    e = kw_best_entry(text)
    if not e:
        return None
    return {
        "kind": "",
        "div": str(e.get("分部工程") or ""),
        "item": str(e.get("关键工序_关键部位") or ""),
        "points": str(e.get("验收要点_原文") or ""),
        "src": "kw",
    }


def build_merged_candidates(text: str, max_vec: int | None = None) -> list[dict[str, Any]]:
    """三源合并候选池：search top3 + 词表选条 + 向量 topN（≥门槛），按工序名去重。"""
    from app.services import acceptance_semantic, embedding
    from app.services.acceptance_ask_together import _INDEX
    from app.services.acceptance_checklists import ITEMS, search

    n_vec = int(max_vec or RERANK_CFG["max_candidates"])
    min_score = float(SEMANTIC_FALLBACK["min_score"])
    pool: dict[str, dict[str, Any]] = {}

    ke = kw_pool_entry(text)
    if ke:
        pool[ke["item"]] = ke

    for h in search(text, limit=3):
        pool.setdefault(str(h["item"]), {
            "kind": str(h.get("kind") or ""),
            "div": str(h.get("div") or ""),
            "item": str(h.get("item") or ""),
            "points": str(h.get("points") or ""),
            "src": "search",
        })

    try:
        entries = [{"kind": k, "no": n_, "unit": u, "div": d, "item": i, "points": p}
                   for k, n_, u, d, i, p in ITEMS]
        if acceptance_semantic._ensure_index():
            matrix = acceptance_semantic._index_matrix
            qv = embedding.embed_query(text)
            if qv is not None and matrix is not None:
                import numpy as np

                sims = matrix @ qv
                order = np.argsort(-sims)[:n_vec]
                for idx in order:
                    sc = float(sims[int(idx)])
                    e = entries[int(idx)]
                    if sc < min_score:
                        continue
                    pool.setdefault(str(e["item"]), {
                        "kind": str(e["kind"]),
                        "div": str(e["div"]),
                        "item": str(e["item"]),
                        "points": str(e["points"]),
                        "src": "vec",
                        "vec_score": round(sc, 3),
                    })
    except Exception:  # noqa: BLE001 — 向量层任何异常只影响池的宽度
        logger.debug("rerank vec pool failed", exc_info=True)

    # 候选的要点正文换成 _INDEX 的 ①②③ 拆分版（与词表路径同源，
    # pick 后直接可当 acceptance_points_for 的 points 用）。
    index_by_name: dict[str, dict[str, Any]] = {}
    for e in _INDEX:
        index_by_name.setdefault(str(e["关键工序_关键部位"]), e)
    for c in pool.values():
        ie = index_by_name.get(c["item"])
        if ie:
            c["split_points"] = [str(p) for p in ie["验收要点_原文"]]
        else:
            c["split_points"] = []
    return list(pool.values())


def build_rerank_messages(text: str, cands: list[dict[str, Any]]) -> list[dict[str, str]]:
    lines = [
        f"{i}. [{c.get('kind') or ''}] 分部:{c.get('div') or ''} "
        f"| 工序:{c.get('item') or ''} | 要点摘要:{_brief(c.get('points'))}"
        for i, c in enumerate(cands, 1)
    ]
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": f"用户说：{text}\n\n候选：\n" + "\n".join(lines)},
    ]


async def rerank_candidates(
    text: str, cands: list[dict[str, Any]] | None = None,
) -> tuple[Optional[dict[str, Any]], str]:
    """LLM 精选。返回 ``(picked_entry_or_None, status)``。

    status：picked / discarded / skipped（skipped 时调用方沿用现有兜底）。
    """
    if not RERANK_CFG["enabled"]:
        return None, "skipped"
    if cands is None:
        cands = build_merged_candidates(text)
    if not cands:
        return None, "skipped"
    try:
        from app.services import model_gateway

        content, _cfg = await asyncio.wait_for(
            model_gateway.chat_completion(
                build_rerank_messages(text, cands),
                temperature=0.0,
                max_tokens=200,
                thinking=False,
                response_format={"type": "json_object"},
            ),
            timeout=RERANK_CFG["timeout_seconds"],
        )
        data = json.loads(content)
        pick = data.get("pick")
        if isinstance(pick, int) and 1 <= pick <= len(cands):
            return cands[pick - 1], "picked"
        return None, "discarded"
    except Exception:  # noqa: BLE001 — 网关/解析异常一律安全降级
        logger.debug("rerank candidates failed", exc_info=True)
        return None, "skipped"
