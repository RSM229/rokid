"""智能体匹配配置加载器。

2026-12-08：把原先散在三个模块里的手工维护常量（验收类型推断规则表、
验收要点匹配词表、旁站清单、危大/排除关键词、泛词黑名单）外置到
``app/data/agent_match_config.json``，改词表不再需要改代码发版。

设计约束：
- 纯数据搬家：本文件只负责读取与类型还原，**不新增/修改任何词条**，
  保证改造前后行为完全一致（回归用 tests/test_image_classification.py 等）。
- 模块加载时读一次（与 municipal_key_processes.json 同款模式）；
  文件缺失或结构非法时直接抛错（fail-fast），不让静默空表进生产。
- 上游使用方（image_classification.PANGZHAN_LIST 等）保持原模块级
  变量名，``routers/image_archive.py`` 的 import 不受影响。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_CONFIG_PATH = Path(__file__).resolve().parents[1] / "data" / "agent_match_config.json"


def _load() -> dict[str, Any]:
    with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    # 结构自检：少任何一个键都视为配置损坏，宁可启动失败也不要静默退化
    required = (
        "point_keywords", "point_prefer_divisions", "noise_texts",
        "acceptance_type_rules", "pangzhan_list",
        "pangzhan_exclusion_keywords", "hazard_keywords",
    )
    missing = [k for k in required if k not in cfg]
    if missing:
        raise RuntimeError(
            f"agent_match_config.json 缺少键: {missing} (path={_CONFIG_PATH})")
    return cfg


_CFG = _load()

# --- acceptance_type.py 使用（有序规则表：关键词 → 类型） ---
ACCEPTANCE_TYPE_RULES: list[tuple[str, str]] = [
    (str(kw), str(kind)) for kw, kind in _CFG["acceptance_type_rules"]
]

# --- acceptance_ask_together.py 使用 ---
POINT_KEYWORDS: tuple[str, ...] = tuple(str(w) for w in _CFG["point_keywords"])
POINT_PREFER_DIVISIONS: tuple[str, ...] = tuple(
    str(w) for w in _CFG["point_prefer_divisions"])
NOISE_TEXTS: frozenset[str] = frozenset(str(w) for w in _CFG["noise_texts"])

# --- image_classification.py 使用 ---
# 每项还原为 (序号:int, 名称:str, 要点短语:str)
PANGZHAN_LIST_CFG: list[tuple[int, str, str]] = [
    (int(no), str(name), str(points))
    for no, name, points in _CFG["pangzhan_list"]
]
PANGZHAN_EXCLUSION_KEYWORDS_CFG: tuple[str, ...] = tuple(
    str(w) for w in _CFG["pangzhan_exclusion_keywords"])
HAZARD_KEYWORDS_CFG: tuple[str, ...] = tuple(
    str(w) for w in _CFG["hazard_keywords"])

# --- 要点匹配的语义检索兜底（可选键；缺省值兜底，老配置文件不受影响） ---
_sf = _CFG.get("semantic_fallback") or {}
SEMANTIC_FALLBACK: dict[str, Any] = {
    "enabled": bool(_sf.get("enabled", True)),
    "min_score": float(_sf.get("min_score", 0.62)),
    "max_results": int(_sf.get("max_results", 3)),
}

# --- ④ LLM rerank 仲裁（可选键；缺省值兜底） ---
_rk = _CFG.get("rerank") or {}
RERANK_CFG: dict[str, Any] = {
    "enabled": bool(_rk.get("enabled", True)),
    "timeout_seconds": float(_rk.get("timeout_seconds", 12)),
    "max_candidates": int(_rk.get("max_candidates", 6)),
}

# --- 同义词典（⑤ 2026-12-08）：键=规范词，值=现场常见别名 ---
# 展开方向统一是「别名 → 规范词」：要点库/词表里写的是规范词，把用户口述的
# 别名（砼/钻桩/拉墙筋…）替换成规范词即可命中。长别名优先替换，防短别名
# 先吃掉长别名的一部分。
_alias_raw: dict[str, list[str]] = _CFG.get("aliases") or {}
ALIAS_TO_CANONICAL: dict[str, str] = {
    str(alias): str(canonical)
    for canonical, aliases in _alias_raw.items()
    for alias in (aliases or [])
    if str(alias) and str(alias) != str(canonical)
}
_LONGEST_ALIAS_FIRST: list[tuple[str, str]] = sorted(
    ALIAS_TO_CANONICAL.items(), key=lambda kv: -len(kv[0]))


def canonicalize_text(text: str) -> str:
    """把查询文本里的别名替换成规范词（无词典时原样返回）。

    防重复展开：文本里已含规范词时跳过该别名——「静载」→「静载试验」这类
    子串型别名，若文本本来就是全称「静载试验」，替换会产生「静载试验试验」。
    """
    out = str(text or "")
    if not _LONGEST_ALIAS_FIRST:
        return out
    for alias, canonical in _LONGEST_ALIAS_FIRST:
        if alias in out and canonical not in out:
            out = out.replace(alias, canonical)
    return out
