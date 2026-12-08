"""要点库语义检索兜底 — bge-small-zh 对 320 条举牌验收条目做向量匹配。

2026-12-08（② 向量化）：关键词路径（acceptance_checklists.search /
acceptance_ask_together.match_points_by_text）对「口述随意、同义改写、错别字」
天然无能为力；本模块用现成的 embedding.py（穗建通 RAG 同一套 bge-small-zh-v1.5
ONNX/CPU 基建）对 ITEMS 全量条目建向量索引，关键词匹配不到时兜底找语义候选。

设计约束：
1. **索引懒加载 + 进程级缓存**：320 条 × 512 维 float32 ≈ 0.65MB，首次调用
   建一次，之后每次匹配只是一次矩阵乘法。
2. **可降级**：模型文件缺失 / 依赖缺失 / 配置开关关闭时返回空列表，
   绝不让兜底层把主链路搞挂（embedding.embed_texts 返回 None 即降级）。
3. **只兜底不越权**：返回的是候选条目（带余弦相似度分数），是否采纳由
   调用方按门槛决定；门槛 min_score 配置在 agent_match_config.json，
   改松紧不用发版。
"""
from __future__ import annotations

import logging
from typing import Any

import numpy as np

from app.services import embedding
from app.services.match_config import SEMANTIC_FALLBACK

logger = logging.getLogger(__name__)

# 嵌入文本里要点全文可能很长，截头即可（工序名+分部是辨识主力）
_POINTS_HEAD = 200

_index_lock_ready: bool = False
_index_matrix: np.ndarray | None = None
_index_entries: list[dict[str, Any]] = []


def _embed_text_for_entry(entry: dict[str, Any]) -> str:
    """条目 → 送入嵌入模型的文本。分部+工序名+要点开头三段拼接。"""
    return "；".join(filter(None, (
        str(entry.get("div") or ""),
        str(entry.get("item") or ""),
        str(entry.get("points") or "")[:_POINTS_HEAD],
    )))


def _ensure_index() -> bool:
    """构建（或复用）条目向量索引。返回索引是否可用。"""
    global _index_lock_ready, _index_matrix, _index_entries
    if _index_lock_ready:
        return _index_matrix is not None and len(_index_entries) > 0
    # 先置位防并发重复构建（构建失败也只试一次，与 embedding._load 同策略）
    _index_lock_ready = True
    if not embedding.available():
        logger.warning("语义兜底不可用：嵌入模型未就绪")
        return False
    from app.services.acceptance_checklists import ITEMS

    _index_entries = [
        {"kind": kind, "no": no, "unit": unit, "div": div,
         "item": item, "points": points}
        for kind, no, unit, div, item, points in ITEMS
    ]
    matrix = embedding.embed_texts(
        [_embed_text_for_entry(e) for e in _index_entries])
    if matrix is None or matrix.shape[0] != len(_index_entries):
        logger.warning("语义兜底索引构建失败")
        _index_matrix = None
        _index_entries = []
        return False
    _index_matrix = matrix
    logger.info("要点语义索引就绪：%d 条", len(_index_entries))
    return True


def semantic_search(text: str, limit: int | None = None,
                    min_score: float | None = None) -> list[dict[str, Any]]:
    """按语义相似度检索举牌验收条目。

    返回结构与 acceptance_checklists.search() 一致（另含 ``score`` 为
    余弦相似度 0~1）。模型不可用 / 开关关闭 / 无命中时返回空列表。
    """
    cfg = SEMANTIC_FALLBACK
    if not cfg.get("enabled"):
        return []
    query = str(text or "").strip()
    if not query:
        return []
    if not _ensure_index() or _index_matrix is None:
        return []
    q_vec = embedding.embed_query(query)
    if q_vec is None:
        return []
    sims = _index_matrix @ q_vec  # 归一化向量：点积即余弦相似度
    threshold = cfg["min_score"] if min_score is None else float(min_score)
    top_n = cfg["max_results"] if limit is None else int(limit)
    order = np.argsort(-sims)[: max(top_n, 1)]
    results: list[dict[str, Any]] = []
    for idx in order:
        score = float(sims[idx])
        if score < threshold:
            break  # argsort 降序，后面的只会更低
        entry = dict(_index_entries[int(idx)])
        entry["score"] = round(score, 4)
        results.append(entry)
    return results


def reset_index() -> None:
    """清空索引缓存（测试用；embedding.reset() 后需一并调用）。"""
    global _index_lock_ready, _index_matrix, _index_entries
    _index_lock_ready = False
    _index_matrix = None
    _index_entries = []
