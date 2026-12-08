"""举牌验收条目的混合检索：BM25 + 向量 + 层级裁剪 + RRF 融合（2026-12-08）。

背景（路线 A 检索升级）：
- 原词法路径 ``acceptance_checklists.search`` 只靠子串/分词计分，口述改写、错别字、
  同义说法天然无能为力；
- ``acceptance_semantic`` 已有 bge 向量索引，但只是「关键词空手时的兜底」，两路从未融合；
- 本模块把两路召回 + 层级分支裁剪合成一条混合检索链路，供
  ``agent_acceptance_scope.search_acceptance_items`` 使用（路线 A 的证据召回层）。

设计约束：
1. **纯检索、无业务猜测**：只做排序与融合，不判定「该选哪条」——最终判断交给
   路线 A 的 LLM（基于返回的候选证据）；
2. **三段可降级**：向量层（embedding 模型缺失/关闭）或 BM25 层（分词失败）任何一层
   不可用时，其余层照常出结果，绝不抛异常；
3. **与现有词法路径同源**：BM25 语料与向量索引都建立在
   ``acceptance_checklists.ITEMS`` 单一数据源上（320 条），条目形状
   （kind/no/unit/div/item/points）与 ``search()`` 完全一致，下游可直接替换。

融合算法（与 rag_index 同思路，简化为两路）：
- BM25 路：jieba 分词 + rank_bm25.BM25Okapi，语料 = 单位|分部|工序|要点 拼接文本；
- 向量路：bge-small-zh-v1.5（embedding.py，ONNX/CPU），索引文本与
  acceptance_semantic 一致（分部|工序|要点前 200 字）；
- RRF（K=60）合并两路名次，再叠加层级分支令牌命中加成（narrow_hits 的裁剪信号
  变成加分项而非硬裁剪，避免误杀：裁剪只在严格子集时安全）；
- prefer_kind 加权：与词法路径同语义（房建/市政消歧）。
"""
from __future__ import annotations

import logging
import threading
from functools import lru_cache
from typing import Any

import numpy as np

from app.services import acceptance_hierarchy, embedding
from app.services.match_config import canonicalize_text

logger = logging.getLogger(__name__)

# RRF 融合常数：与 rag_index.RRF_K 同值（信息检索常规取值，压平头部名次差距）
RRF_K = 60

# 向量路权重 > BM25：口述场景（「刷了遍防水胶」）词面证据弱、语义证据强，
# 实测 acceptance_rerank 注释里的案例：正确答案 BM25 排 15、向量 0.034 分仍然可辨。
VECTOR_WEIGHT = 1.5
BM25_WEIGHT = 1.0

# 层级分支令牌命中加成：命中分支（单位|分部）的条目按 RRF 分同源尺度加分
_BRANCH_BONUS = 0.35

# prefer_kind 消歧加权：与词法路径 search() 的 +50 分语义对齐（缩放到 RRF 尺度）
_KIND_BONUS = 0.5

# 每路召回深度：融合前各取 top-N（N 大一些保证融合有足够候选）
_RECALL_TOP = 40

# 要点文本参与 BM25 语料的截断长度（要点全文太长会稀释工序名的 IDF）
_POINTS_HEAD = 120


# ---------------------------------------------------------------- 索引缓存（进程级）

_index_lock = threading.Lock()
_index_ready: bool = False
_index_entries: list[dict[str, Any]] = []
_index_matrix: np.ndarray | None = None            # 条目向量矩阵 (n, 512)
_index_tokens: list[list[str]] | None = None       # 条目 jieba 分词结果
_bm25: Any | None = None                           # BM25Okapi 实例


def _embed_text_for_entry(entry: dict[str, Any]) -> str:
    """条目 → 向量索引文本（与 acceptance_semantic._embed_text_for_entry 一致）。"""
    return "|".join(filter(None, (
        str(entry.get("div") or ""),
        str(entry.get("item") or ""),
        str(entry.get("points") or "")[:200],
    )))


def _bm25_text_for_entry(entry: dict[str, Any]) -> str:
    """条目 → BM25 语料文本。单位/分部/工序全量 + 要点前 120 字。"""
    return " ".join(filter(None, (
        str(entry.get("unit") or ""),
        str(entry.get("div") or ""),
        str(entry.get("item") or ""),
        str(entry.get("points") or "")[:_POINTS_HEAD],
    )))


def _ensure_index() -> bool:
    """构建（或复用）混合索引。返回是否可用（不可用时调用方降级词法路径）。"""
    global _index_ready, _index_entries, _index_matrix, _index_tokens, _bm25
    if _index_ready:
        return bool(_index_entries)
    with _index_lock:
        if _index_ready:
            return bool(_index_entries)
        # 先置位防并发重复构建（失败也只试一次，与 embedding._load 同策略）
        _index_ready = True
        from app.services.acceptance_checklists import ITEMS

        _index_entries = [
            {"kind": kind, "no": no, "unit": unit, "div": div,
             "item": item, "points": points}
            for kind, no, unit, div, item, points in ITEMS
        ]
        if not _index_entries:
            logger.warning("混合检索索引为空：ITEMS 加载失败")
            return False

        # 向量层（可降级：模型缺失 → matrix=None，仅 BM25 路）
        _index_matrix = None
        if embedding.available():
            matrix = embedding.embed_texts(
                [_embed_text_for_entry(e) for e in _index_entries])
            if matrix is not None and matrix.shape[0] == len(_index_entries):
                _index_matrix = matrix
            else:
                logger.warning("混合检索向量索引构建失败，仅用 BM25 路")
        else:
            logger.info("嵌入模型不可用，混合检索仅用 BM25 路")

        # BM25 层（可降级：rank_bm25/jieba 缺失 → tokens=None，仅向量路）
        _index_tokens = None
        _bm25 = None
        try:
            from rank_bm25 import BM25Okapi

            tokens = [_cut(_bm25_text_for_entry(e)) for e in _index_entries]
            if any(tokens):
                _index_tokens = tokens
                _bm25 = BM25Okapi(tokens)
        except Exception as exc:  # noqa: BLE001
            logger.debug("BM25 索引构建失败，仅用向量路：%s", exc)

        logger.info(
            "验收混合检索索引就绪：%d 条（向量=%s, BM25=%s）",
            len(_index_entries),
            "on" if _index_matrix is not None else "off",
            "on" if _bm25 is not None else "off",
        )
        return True


def _cut(text: str) -> list[str]:
    """jieba 分词，丢弃纯空白 token（与 rag_index._cut 同实现）。"""
    if not text:
        return []
    try:
        import jieba

        return [token for token in jieba.lcut(text) if token.strip()]
    except Exception:  # noqa: BLE001  jieba 不可用时 BM25 路整体降级
        return []


def reset_index() -> None:
    """清空索引缓存（测试用；embedding.reset() 后需一并调用）。"""
    global _index_ready, _index_entries, _index_matrix, _index_tokens, _bm25
    with _index_lock:
        _index_ready = False
        _index_entries = []
        _index_matrix = None
        _index_tokens = None
        _bm25 = None


# ---------------------------------------------------------------- 混合检索

def hybrid_search(
    text: str,
    *,
    limit: int = 5,
    prefer_kind: str | None = None,
) -> list[dict[str, Any]]:
    """BM25 + 向量 + 层级加成的混合检索。返回条目形状与 ``search()`` 一致。

    排序分是融合后的相对分（含 RRF + 分支加成 + kind 加权），与词法路径的
    计分制不同：本函数只负责「把最相关的候选排到前面」，最终选择由
    路线 A 的 LLM 基于候选证据做出。

    任何一层不可用都自动降级；所有层都不可用时返回空列表（调用方回退词法路径）。
    """
    query = canonicalize_text(str(text or "").strip())
    if not query or limit <= 0:
        return []
    if not _ensure_index():
        return []
    if _index_matrix is None and _bm25 is None:
        return []

    n = len(_index_entries)
    scores = np.zeros(n, dtype=np.float64)
    arms: list[str] = []

    # ---- ① BM25 路 -----------------------------------------------------
    if _bm25 is not None:
        try:
            query_tokens = _cut(query)
            if query_tokens:
                bm25_scores = np.asarray(
                    _bm25.get_scores(query_tokens), dtype=np.float64)
                if bm25_scores.shape[0] == n and float(bm25_scores.max()) > 0:
                    ceiling = float(bm25_scores.max())
                    # 路内归一化成 0~1 强度（与 rag_index 的 _fusion_strength 同思路：
                    # 保留 RRF 的名次主信号，但路内断层领先不完全抹平）
                    strengths = np.clip(bm25_scores / max(ceiling, 1e-9), 0.0, 1.0)
                    order = np.argsort(-strengths)[:_RECALL_TOP]
                    for rank, pos in enumerate(order, start=1):
                        if strengths[int(pos)] <= 0:
                            break
                        scores[int(pos)] += (
                            BM25_WEIGHT * strengths[int(pos)] / (RRF_K + rank))
                    arms.append("bm25")
        except Exception as exc:  # noqa: BLE001
            logger.debug("BM25 打分失败：%s", exc)

    # ---- ② 向量路 -----------------------------------------------------
    if _index_matrix is not None:
        try:
            q_vec = embedding.embed_query(query)
            if q_vec is not None:
                sims = _index_matrix @ q_vec  # 归一化向量：点积即余弦
                if sims.shape[0] == n:
                    # 余弦有负值：线性折算成 0~1（0.5=不相关基线）
                    strengths = np.clip((sims + 1.0) / 2.0, 0.0, 1.0)
                    order = np.argsort(-strengths)[:_RECALL_TOP]
                    for rank, pos in enumerate(order, start=1):
                        scores[int(pos)] += (
                            VECTOR_WEIGHT * strengths[int(pos)] / (RRF_K + rank))
                    arms.append("vector")
        except Exception as exc:  # noqa: BLE001
            logger.debug("向量打分失败：%s", exc)

    if not arms:
        return []

    # ---- ③ 层级分支加成 + kind 消歧（对已召回候?） ------------------------
    branch_tokens = acceptance_hierarchy.division_segments(query)
    prefer = prefer_kind if prefer_kind in ("房建", "市政") else None
    if branch_tokens or prefer:
        top_pool = np.argsort(-scores)[: max(limit * 3, 15)]
        for pos in top_pool:
            entry = _index_entries[int(pos)]
            bonus = 0.0
            if branch_tokens:
                branch = "|".join(x for x in (
                    entry.get("kind"), entry.get("unit"),
                    entry.get("div"), entry.get("item")) if x)
                if any(token in branch for token in branch_tokens):
                    bonus += _BRANCH_BONUS
            if prefer and entry.get("kind") == prefer:
                bonus += _KIND_BONUS
            if bonus:
                scores[int(pos)] += bonus / (RRF_K + 1)

    # ---- ④ 出结果 ------------------------------------------------------
    order = np.argsort(-scores)[:limit]
    results: list[dict[str, Any]] = []
    for pos in order:
        if float(scores[int(pos)]) <= 0:
            break
        entry = dict(_index_entries[int(pos)])
        entry["score"] = round(float(scores[int(pos)]) * (RRF_K + 1), 4)
        entry["matched_by"] = "+".join(arms)
        results.append(entry)
    return results
