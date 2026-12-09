"""层级树消歧（⑦ 2026-12-08）— 单位工程→分部工程→关键工序 三级分支上下文。

解决的问题：
1. 同名工序散落在多个分部（「管道接口连接」在给排水管道工程下 5 次），
   打分并列时strong_match 失败 / match_points 任取其一；
2. 候选列表被无关分部的弱命中占满（「路基压实度」混进轨道交通、房建土方）。

机制：从 ITEMS 分支词表（单位工程、分部工程切段、关键工序名）里找查询文本
命中的「分支令牌」，用令牌圈定分支上下文：
- ``narrow_hits``：把候选集裁剪到上下文分支内（严格子集才生效，防误杀）；
- ``strong_match_hier``：先裁剪再走原 strong 规则，裁剪后有胜出即用，
  否则回退全量 strong_match——只增益不倒退；
- ``division_segments``：给 match_points_by_text 的分部上下文加分用。

令牌防噪：切段剥掉括注；「其他/安装/试验」等泛词令牌进停用表；
单位/分部名剥尾缀「工程」生成补充令牌（「桥梁」↔「桥梁工程」）。
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Optional

_BRACKET_RE = re.compile(r"[（(].*?[)）]")
_SPLIT_RE = re.compile(r"[·、/／,，;；\s]+")
# 出现在分支名里的泛词不做上下文令牌（会造成几乎全表命中）
_STOP_TOKENS = frozenset((
    "其他", "安装", "施工", "试验", "验收", "检查", "处理", "工程", "材料",
    "设备", "结构", "系统", "工程",
))
_TAIL_STRIP = ("工程", "施工")


@lru_cache(maxsize=1)
def _token_map() -> dict[str, set[str]]:
    """分支令牌 → 含该令牌的分支描述集合（branch = 单位|分部|工序 拼接）。"""
    from app.services.acceptance_checklists import ITEMS

    token_map: dict[str, set[str]] = {}
    for kind, _no, unit, div, item, _points in ITEMS:
        branch = "|".join(x for x in (kind, unit, div, item) if x)
        tokens: set[str] = set()
        for raw in (unit, div, item):
            if not raw:
                continue
            cleaned = _BRACKET_RE.sub("", raw)
            for seg in _SPLIT_RE.split(cleaned):
                seg = seg.strip()
                if not seg:
                    continue
                tokens.add(seg)
                for tail in _TAIL_STRIP:
                    if seg.endswith(tail) and len(seg) > len(tail) + 1:
                        tokens.add(seg[: -len(tail)])
        for token in tokens:
            if token in _STOP_TOKENS or len(token) < 2:
                continue
            token_map.setdefault(token, set()).add(branch)
    return token_map


@lru_cache(maxsize=1)
def _branch_token_map() -> dict[str, set[str]]:
    """只含**单位工程/分部工程**层级的分支令牌表（不含关键工序名）。

    🔴 2026-12-09：工序名是分支树的叶子，不是分支。若把工序名当分支令牌，
    「分层施工验收」这类查询会用叶子裁剪自己——候选被塌缩成唯一那条工序，
    跨专业场景（市政项目说房建术语「分层施工验收」）下唯一剩余候选恰好专业
    不符，模型只能报「候选专业与项目冲突」并反问，验收要点整条链路失效。
    裁剪用途因此改用只含上两级的令牌表；工序名仍在 ``division_segments``
    里（供加分与精确通道用），保持既有契约不变。
    """
    from app.services.acceptance_checklists import ITEMS

    token_map: dict[str, set[str]] = {}
    for kind, _no, unit, div, item, _points in ITEMS:
        branch = "|".join(x for x in (kind, unit, div, item) if x)
        tokens: set[str] = set()
        for raw in (unit, div):
            if not raw:
                continue
            cleaned = _BRACKET_RE.sub("", raw)
            for seg in _SPLIT_RE.split(cleaned):
                seg = seg.strip()
                if not seg:
                    continue
                tokens.add(seg)
                for tail in _TAIL_STRIP:
                    if seg.endswith(tail) and len(seg) > len(tail) + 1:
                        tokens.add(seg[: -len(tail)])
        for token in tokens:
            if token in _STOP_TOKENS or len(token) < 2:
                continue
            token_map.setdefault(token, set()).add(branch)
    return token_map


def branch_context_tokens(text: str) -> list[str]:
    """查询文本命中的**分支层级**令牌（单位/分部，不含工序名）。供裁剪用。"""
    q = str(text or "").strip()
    if not q:
        return []
    return [token for token in _branch_token_map() if token in q]


def division_segments(text: str) -> list[str]:
    """查询文本里命中的分支令牌（长令牌优先）。供加分与裁剪共用。"""
    q = str(text or "").strip()
    if not q:
        return []
    return [token for token in _token_map() if token in q]


def _entry_branch(entry: dict[str, Any]) -> str:
    return "|".join(
        x for x in (entry.get("kind"), entry.get("unit"),
                    entry.get("div"), entry.get("item")) if x)


_KIND_PREFIX_RE = re.compile(r"^\s*[\[\(（]?\s*(房建|市政)\s*[\]\)）]?\s*")


@lru_cache(maxsize=1)
def _item_name_index() -> list[tuple[str, dict[str, Any]]]:
    from app.services.acceptance_checklists import ITEMS

    # score=200 为精确命中的名义分（下游/测试按强命中 dict 形状消费）
    return [(item, {"kind": kind, "no": no, "unit": unit, "div": div,
                    "item": item, "points": points, "score": 200})
            for kind, no, unit, div, item, points in ITEMS]


def resolve_by_item_name(text: str) -> Optional[dict[str, Any]]:
    """工序名精确通道：查询文本包含**完整工序名**时直接命中。

    2026-12-08 ⑩ 点选：chips 原文（'[房建]工序名（分部）'）回传时，括注
    里的泛分支词（如「地基与基础」）会撞出同级候选、令打分领先差不足；
    精确通道按最长工序名子串命中，同名多条再用分支令牌收窄，仍多解返回
    None（回退原打分链路，不比旧版差）。
    """
    t = _KIND_PREFIX_RE.sub("", str(text or "")).strip()
    if len(t) < 4:
        return None
    matches = [(name, meta) for name, meta in _item_name_index()
               if name and name in t]
    if not matches:
        return None
    best = max(len(name) for name, _ in matches)
    top = [meta for name, meta in matches if len(name) == best]
    if len(top) > 1:
        toks = division_segments(t)
        if toks:
            narrowed = [m for m in top
                        if any(tok in _entry_branch(m) for tok in toks)]
            if len(narrowed) == 1:
                top = narrowed
    if len(top) == 1:
        return top[0]
    return None


def narrow_hits(text: str, hits: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """把候选裁剪到分支上下文内。返回 (裁剪后候选, 命中令牌)。

    只在裁剪结果是**严格非空子集**时生效；上下文没圈住任何候选（令牌噪声）
    或没裁掉任何候选（无增益）时原样返回。

    🔴 2026-12-09：裁剪令牌改用 ``branch_context_tokens``（只含单位/分部层级）。
    原先用 ``division_segments``（含工序名）会用叶子裁剪自己——候选塌缩成
    唯一那条工序，跨专业场景下唯一剩余候选专业与项目不符，模型只能报冲突
    并反问，验收要点链路整条失效。
    """
    tokens = branch_context_tokens(text)
    if not tokens or not hits:
        return hits, tokens
    kept = [h for h in hits
            if any(token in _entry_branch(h) for token in tokens)]
    if kept and len(kept) < len(hits):
        return kept, tokens
    return hits, tokens


def strong_match_hier(text: str, prefer_kind: Optional[str] = None) -> Optional[dict[str, Any]]:
    """层级消歧版强命中：先裁剪再走原 strong 规则，裁剪不出胜出则回退全量。

    任何情况下都不会比 ``acceptance_checklists.strong_match`` 更差：
    裁剪成功且胜出 → 更准；其余情形 → 与原版逐字节一致。
    """
    from app.services.acceptance_checklists import strong_match

    exact = resolve_by_item_name(text)
    if exact:
        # 精确通道与原版命中同一条时，直接返回原版结果（分数同源），
        # 保证「无上下文查询逐字节等于原版」的 ⑦ 契约；精确通道只在
        # 原版没命中的场景（chips 回传、口语全称）提供真增益。
        full0 = strong_match(text, prefer_kind=prefer_kind)
        if full0 and _entry_branch(full0) == _entry_branch(exact):
            return full0
        return exact
    full = strong_match(text, prefer_kind=prefer_kind)
    hits = [d for d in search_hits(text, prefer_kind=prefer_kind) if d["score"] >= 120]
    tokens = division_segments(text)
    if not tokens or not hits:
        return full
    kept = [h for h in hits if any(token in _entry_branch(h) for token in tokens)]
    if not kept or len(kept) == len(hits):
        return full
    top, second = kept[0], kept[1] if len(kept) > 1 else None
    if top["score"] >= 130:
        if second is None or top["score"] - second["score"] >= 50:
            return top
    if len(kept) == 1:
        return top
    return full


def search_hits(text: str, prefer_kind: Optional[str] = None) -> list[dict[str, Any]]:
    """全量 search 薄封装（便于测试替身与后续语义接入）。"""
    from app.services.acceptance_checklists import search

    return search(text or "", limit=100, prefer_kind=prefer_kind)


def context_boost_for_division(entry_division: str, text: str) -> bool:
    """该条目的分部（含单位）分支是否被查询文本的令牌圈中。加分判据。"""
    tokens = division_segments(text)
    if not tokens:
        return False
    branch = str(entry_division or "")
    return any(token in branch for token in tokens)
