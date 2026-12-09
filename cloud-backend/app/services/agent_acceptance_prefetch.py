"""验收意图的服务端确定性预取（2026-12-09）。

背景
----
验收工序识别靠模型在 37 个工具里「记得」调用 ``resolve_acceptance_scope``，
实测不稳定：同一句「记录验收工作：分层施工验收」有时调、有时不调；不调时
模型只能凭字面反问「部位+分层+工序+验收类型」，验收要点整条链路不生效
（线上 2026-12-09 11:58 实测即此症状）。

检索是**服务端职责**，不该依赖模型记性。本模块在 runtime 主循环第一步之前
按需自行检索一次，把候选与要点作为「上一步工具带回的上下文」注入 inbox，
模型直接看到证据即可继续，不再需要自己选路。

边界
----
- 只在**验收记录意图** + **首轮无历史**时触发，不误伤巡视/旁站/普通问答；
- 任何异常静默降级（返回空串），绝不阻断对话；
- 本模块只提供**证据**，不替模型做业务决定（选哪个工序、填什么字段）。
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

# 验收意图触发词：类型词 + 常见动作说法。
# 「验收」二字出现即认为可能要做验收记录；动作词用于排掉
# 「验收标准是什么」「依据哪条规范」这类**问答**意图（走 query_regulation）。
_ACCEPT_INTENT_RE = re.compile(
    r"(验收|检验批|隐蔽工程|举牌)"
)
# 纯问答信号：出现这些词时不做预取（问的是规范/标准/依据，不是让我记一条）。
_QA_SIGNAL_RE = re.compile(
    r"(依据|规范|标准|条文|哪一条|第几条|怎么要求|应符合|如何规定|"
    r"什么叫|是什么意思|解释|区别)"
)


def looks_like_acceptance_intent(
    message: str,
    *,
    material: str = "",
    has_history: bool = False,
) -> bool:
    """判断本轮是否是「要记一条验收记录」的意图。

    - 首轮（无历史）才可能触发：多轮续办时模型手里已有上下文或草稿，
      预取反而可能与已有状态打架；
    - 出现问答信号词（依据/规范/第几条…）不触发：那是查规范不是建记录。
    """
    text = " ".join(x for x in (str(message or ""), str(material or "")) if x).strip()
    if not text or has_history:
        return False
    if _QA_SIGNAL_RE.search(text):
        return False
    return bool(_ACCEPT_INTENT_RE.search(text))


def _fmt_candidates(scope: dict[str, Any], limit: int = 6) -> str:
    """把 scope 结果压成模型易读的证据块（含要点原文）。"""
    candidates = scope.get("candidates") or []
    lines: list[str] = []
    for idx, cand in enumerate(candidates[:limit], 1):
        kind = str(cand.get("kind") or "")
        div = str(cand.get("division") or "")
        proc = str(cand.get("key_process") or "")
        points = [str(p).strip() for p in (cand.get("check_points") or []) if str(p).strip()]
        head = f"[{idx}] {kind}｜{div}｜{proc}" if kind or div or proc else f"[{idx}] {proc}"
        if points:
            head += "\n" + "\n".join(points)
        lines.append(head)
    return "\n".join(lines)


async def prefetch_acceptance_evidence(
    *,
    message: str,
    material: str = "",
    project: Any = None,
    prefer_kind: Optional[str] = None,
) -> str:
    """验收意图预取：返回可直接注入 inbox 的证据文本（失败返回空串）。

    证据只来自本地验收清单检索 + 该工具内部的模型理解，不额外编造。
    """
    try:
        from app.services import agent_acceptance_scope

        scope = await agent_acceptance_scope.resolve_acceptance_scope(
            message=message, material=material, project=project, prefer_kind=prefer_kind,
        )
    except Exception:  # noqa: BLE001 预取失败绝不影响主对话
        return ""

    if not scope.get("ok"):
        return ""

    selected = scope.get("selected") or {}
    parts: list[str] = ["【本地验收清单检索结果（服务端已查，非你臆测）】"]
    status = str(scope.get("status") or "")
    if selected:
        proc = str(selected.get("key_process") or "")
        div = str(selected.get("division") or "")
        kind = str(selected.get("kind") or "")
        parts.append(
            f"最匹配条目：{kind}｜{div}｜{proc}"
            f"（匹配度 {selected.get('confidence')}，来源 {selected.get('source_id')}）"
        )
        points = [str(p).strip() for p in (selected.get("check_points") or []) if str(p).strip()]
        if points:
            parts.append("该条目验收要点（照此向用户逐项确认，不要另编）：\n" + "\n".join(points))
        reason = str(selected.get("reason") or "")
        if reason:
            parts.append("匹配依据：" + reason)
    elif status == "ambiguous":
        parts.append("未唯一确定工序，候选如下：")

    cands = _fmt_candidates(scope)
    if cands:
        if selected:
            parts.append("其他候选（若用户澄清指向别的工序，可改选）：")
        else:
            parts.append("候选条目：")
        parts.append(cands)

    missing = [str(x) for x in (scope.get("missing_fields") or [])]
    if missing:
        parts.append("工具判定的缺口字段：" + "、".join(missing))
    ask_user = str(scope.get("ask_user") or "")
    if ask_user:
        parts.append("工具建议的追问：" + ask_user)
    return "\n".join(parts).strip()
