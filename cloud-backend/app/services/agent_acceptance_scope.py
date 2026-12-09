from __future__ import annotations

import asyncio
import re
from typing import Any

from app.services import acceptance_custom_store, acceptance_checklists, acceptance_hierarchy, agent_llm_json
from app.services.acceptance_hybrid import hybrid_search
from app.services.acceptance_type import infer_acceptance_type


def _clean(text: Any, limit: int = 4000) -> str:
    return str(text or "").strip()[:limit]


# 命中清单后的缺口一律由服务端按真源重写，避免 LLM 把「验收时间/验收类型」
# 这类系统已带出的字段写进 ask_user 让模型照抄反问。
_ASK_LABELS = {
    "acceptance_target": "验收部位", "participants": "参与人员",
    "result": "验收结果", "evidence": "证据材料",
    "key_process": "关键工序", "project_scope": "工程范围",
}


def _ask_from_missing(missing_fields: list[str]) -> str:
    labels = [_ASK_LABELS.get(str(x), str(x)) for x in missing_fields]
    return ("请补充" + "、".join(labels) + "。") if labels else ""


# 归一化：只留实义字符，用于「用户原话里的工序名」与清单条目的精确比对。
_STRIP_RE = re.compile("[" + r"\s，。、；：:（）()\[\]【】“”‘’\"'—_·/" + r"\\" + r"\-" + "]+")


def _exact_process_hit(query: str, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """用户原话里完整出现清单工序名时锁定该候选（真源精确证据）。

    🔴 2026-12-09：项目工程类型（市政/房建）只是**检索偏好**，不能推翻用户
    明确说出的工序名。市政项目说「分层施工验收」，应命中房建清单第 2 条，
    而不是被 ``prefer_kind=市政`` 挤到「地基处理」或判成 ambiguous。
    清单工序名来自 xlsx 真源，此处是数据驱动的精确匹配，不是硬编码词表。

    只在最长命中唯一时锁定，避免多个工序名互相包含时误判。
    """
    q = _STRIP_RE.sub("", str(query or ""))
    if not q:
        return None
    hits: list[tuple[int, dict[str, Any]]] = []
    for item in items:
        proc = _STRIP_RE.sub("", str(item.get("key_process") or ""))
        if not proc:
            continue
        if proc in q or (len(q) >= 2 and q in proc and len(proc) - len(q) <= 2):
            hits.append((len(proc), item))
    if not hits:
        return None
    longest = max(n for n, _ in hits)
    exact = [item for n, item in hits if n == longest]
    return exact[0] if len(exact) == 1 else None


def search_acceptance_items(
    query: str,
    *,
    project: Any = None,
    prefer_kind: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """从本地验收清单检索候选工序/验收要点（证据来源，不做业务猜测）。"""
    q = _clean(query, 500)
    if not q:
        return {"ok": False, "items": [], "reason": "empty_query", "query": ""}
    kind = prefer_kind if prefer_kind in ("房建", "市政") else None
    if not kind and project is not None:
        explicit = str(getattr(project, "eng_type", "") or "").strip()
        if explicit in ("房建", "市政"):
            kind = explicit
    # 混合检索（BM25 + 向量 + 层级加成）优先；任何一层不可用自动降级，
    # 全部不可用时回退词法路径，保证检索链路永不因模型缺失而空手。
    hits: list[dict[str, Any]] = []
    try:
        hits = hybrid_search(q, limit=max(limit * 4, 20), prefer_kind=kind)
    except Exception:  # noqa: BLE001 混合层异常不阻断，回退词法路径
        hits = []
    if not hits:
        hits = acceptance_checklists.search(q, limit=max(limit * 4, 20), prefer_kind=kind)
    hits, branch_hints = acceptance_hierarchy.narrow_hits(q, hits)
    if not hits:
        hits = hybrid_search(q, limit=max(limit, 5), prefer_kind=kind) or acceptance_checklists.search(
            q, limit=max(limit, 5), prefer_kind=kind)
    # 🔍 自定义条目合并：active 的现场口述条目并进候选池参与统一竞争。
    # 精确命中（工序名完整出现，得分≥0.8）排在内置清单前——用户明确点名
    # 的自定义工序优先；弱相关条目追加在尾部，拿不到前 limit 名就不带出。
    custom_pool = _merged_custom_pool(q, project=project, kind=kind)
    if custom_pool:
        scored = [(acceptance_custom_store.score_custom_against_query(h, q), h) for h in custom_pool]
        scored = [x for x in scored if x[0] > 0]
        strong = [h for s, h in scored if s >= 0.8]
        weak = [h for s, h in scored if s < 0.8]
        hits = strong + hits + weak
    items: list[dict[str, Any]] = []
    for hit in hits[: max(1, limit)]:
        points = [line.strip() for line in str(hit.get("points") or "").split("\n") if line.strip()]
        if hit.get("source") == "custom":
            source_id = f"acceptance_custom:{hit.get('custom_id', '')}"
        else:
            source_id = f"acceptance:{hit.get('kind', '')}:{hit.get('no', '')}:{hit.get('item', '')}"
        items.append({
            "source_id": source_id,
            "kind": hit.get("kind"),
            "no": hit.get("no"),
            "unit": hit.get("unit"),
            "division": hit.get("div"),
            "key_process": hit.get("item"),
            "check_points": points,
            "check_points_text": str(hit.get("points") or ""),
            "acceptance_type": hit.get("acceptance_type") or "",
            "source": hit.get("source") or "",
        })
    return {"ok": bool(items), "query": q, "prefer_kind": kind, "branch_hints": branch_hints, "items": items}


def _merged_custom_pool(
    query: str,
    *,
    project: Any = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """同步上下文里取自定义候选池：读 60s 缓存快照。

    search_acceptance_items 是同步函数（工具层/预取层都同步调用），这里不能
    await；异步入口 ``resolve_acceptance_scope`` 会先 ``load_custom_items()``
    预载缓存，之后的同步检索直接命中。冷缓存时返回空列表（等价于不合并，
    行为与合并功能上线前完全一致）。
    """
    project_id = getattr(project, "id", None)
    cache = acceptance_custom_store._cache.get("active")
    if cache:
        _, cached = cache
        if cached:
            return acceptance_custom_store.custom_candidates(
                cached, project_id=project_id, prefer_kind=kind,
            )
    return []


async def resolve_acceptance_scope(
    *,
    message: str,
    material: str = "",
    project: Any = None,
    prefer_kind: str | None = None,
) -> dict[str, Any]:
    """路线A：检索候选证据 + LLM 结构化理解，不使用规则兜底猜测。"""
    query = " ".join(part for part in (_clean(message, 500), _clean(material, 800)) if part).strip()
    # 🔍 异步上下文预载自定义条目缓存（60s TTL），让同步检索层直接命中；
    # 加载失败静默降级为纯内置清单，绝不阻断验收链路。
    try:
        await acceptance_custom_store.load_custom_items()
    except Exception:  # noqa: BLE001
        pass
    search = search_acceptance_items(query, project=project, prefer_kind=prefer_kind, limit=6)
    items = search.get("items") or []
    if not items:
        return {
            "ok": False,
            "status": "no_match",
            "query": query,
            "prefer_kind": search.get("prefer_kind"),
            "candidates": [],
            "selected": None,
            "missing_fields": [],
            "ask_user": (
                "本地验收清单里没有命中可确认的候选工序。你可以直接口述验收要点"
                "（逐条说明），我会按口述记录并生成草稿条目，审核后即可沉淀进验收清单，"
                "下次同工序直接带出。也可以补充关键工序/检验批名称、部位或工程类型，"
                "我再按你补充的信息匹配对应验收要点。"
            ),
            "evidence": [],
        }

    # 🔴 精确工序名优先于项目类型偏好：用户原话里完整出现某条工序名时，
    # 该条目即为唯一证据，项目类型不得把它判成 ambiguous 或改选别的工序。
    locked = _exact_process_hit(query, items)
    if locked is not None:
        locked_note = (
            f"\n5) 【硬约束】用户原话里完整出现了清单里的工序名"
            f"「{locked.get('key_process')}」（清单第 {locked.get('no')} 条，{locked.get('kind')}）。"
            f"这是确定性证据：项目工程类型只是检索偏好，不得据此改选其他工序或判 ambiguous。"
            f"selected_index 必须指向该条（索引 "
            f"{next((i for i, it in enumerate(items, 1) if it is locked), 1)}）。\n"
        )
    else:
        locked_note = ""

    prompt = (
        "你是工程监理助手。任务：根据用户描述/现场观察，从候选验收条目中判断本次关键工序与验收范围。"
        "必须遵守：\n"
        "1) 只能依据给定候选条目和用户/材料中的信息判断，不能编造候选之外的工序、验收要点或规范结论。\n"
        "2) 没有水印时，不要臆测水印字段；缺失信息通过 missing_fields 和 ask_user 明确指出。\n"
        "3) 若信息不足以唯一确定，selected_index=null，并给出 ask_user（一次只问最关键的1-3个问题，优先给候选选项）。\n"
        "4) 只输出 JSON 对象。\n"
        + locked_note
        + (
            "用户在记录验收工作时说的工序名（如「分层施工验收」）就是清单条目名，"
            "即使与项目工程类型不同也必须照该条输出要点。\n"
            if locked is not None else ""
        )
        + "\n"
        "JSON字段："
        "selected_index(1-based整数或null), "
        "confidence(0到1数字), "
        "reason(简短依据), "
        "key_process(字符串), "
        "acceptance_type(\"隐蔽工程\"|\"检验批\"|\"进场验收\"|\"分项工程验收\"|\"分部工程验收\"|\"单位工程验收\"|\"竣工验收\"|\"预验收\"|\"\"), "
        "acceptance_target(字符串), "
        "missing_fields(字符串数组，只能包含:key_process,acceptance_target,acceptance_type,project_scope,time,participants,result,evidence), "
        "ask_user(字符串), "
        "user_confirmed_fields(对象,可选)。\n\n"
        f"用户描述：{_clean(message, 1200)}\n"
        f"图片/材料观察（可能不完整）：{_clean(material, 1800)}\n"
        f"项目工程类型(仅当明确给出)：{_clean(search.get('prefer_kind') or '', 20)}\n"
        f"候选验收条目（唯一证据来源）：{_compact_candidates(items)}"
    )
    decision = await agent_llm_json.llm_json(prompt, system="只输出JSON对象。不要编造候选外信息。", temperature=0.1) or {}

    selected_item = _pick_selected_item(decision.get("selected_index"), items)
    # 🔴 双保险：LLM 若仍无视硬约束判 ambiguous，服务端确定性锁定精确命中，
    # 保证「用户原话点名工序名」时验收要点链路绝不因模型判断漂移而断。
    if selected_item is None and locked is not None:
        selected_item = locked
    confidence = _float(decision.get("confidence"), 0.0)
    if selected_item is locked:
        confidence = max(confidence, 0.99)
    missing_fields = _normalize_missing(decision.get("missing_fields"))
    ask_user = _clean(decision.get("ask_user"), 300)
    reason = _clean(decision.get("reason"), 300)
    acceptance_type = _clean(decision.get("acceptance_type"), 30)
    acceptance_target = _clean(decision.get("acceptance_target"), 120)
    key_process = _clean(decision.get("key_process"), 120)

    selected = None
    if selected_item:
        # 🔴 2026-12-09：验收要点表本身就是「隐蔽工程实施举牌验收内容」，
        # 命中清单工序即按真源带出验收类型，不再把它当缺口反问用户。
        # 与写入链路 agent_tools 同源用 infer_acceptance_type（分部+工序），
        # 推断不出时按表名默认「隐蔽工程」（举牌验收），不臆造候选之外的类型。
        if not acceptance_type:
            _atype_src = " ".join(str(x or "") for x in (
                selected_item.get("division"), selected_item.get("key_process")))
            acceptance_type = infer_acceptance_type(_atype_src) or "隐蔽工程"
        # 🔴 2026-12-09：验收类型按 xlsx 真源带出；验收时间按系统当前时间
        # 自动记录，两者都不属于用户缺口，不能进 ask_user 让模型反问。
        missing_fields = [x for x in missing_fields
                          if x not in ("acceptance_type", "time")]
        ask_user = _ask_from_missing(missing_fields)
        selected = {
            "kind": selected_item.get("kind"),
            "division": selected_item.get("division"),
            "sub_item": selected_item.get("division"),
            "key_process": key_process or selected_item.get("key_process"),
            "acceptance_type": acceptance_type,
            "acceptance_target": acceptance_target,
            "check_points": selected_item.get("check_points") or [],
            "check_points_text": selected_item.get("check_points_text") or "",
            "confidence": round(max(0.0, min(1.0, confidence)), 2),
            "reason": reason,
            "source_id": selected_item.get("source_id"),
            "source_no": selected_item.get("no"),
        }
    status = "matched" if selected_item else "ambiguous"
    return {
        "ok": True,
        "status": status,
        "query": query,
        "prefer_kind": search.get("prefer_kind"),
        "selected": selected,
        "candidates": [_candidate(item) for item in items],
        "missing_fields": missing_fields,
        "ask_user": ask_user,
        "reason": reason,
        "evidence": [selected_item] if selected_item else [],
    }


def _pick_selected_item(value: Any, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    idx: int | None = None
    if isinstance(value, int):
        idx = value
    elif isinstance(value, str) and value.strip().isdigit():
        idx = int(value.strip())
    if idx is None or idx < 1 or idx > len(items):
        return None
    return items[idx - 1]


def _candidate(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_id": item.get("source_id"),
        "kind": item.get("kind"),
        "no": item.get("no"),
        "division": item.get("division"),
        "key_process": item.get("key_process"),
        "check_points": item.get("check_points") or [],
    }


def _compact_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, item in enumerate(items, 1):
        points = item.get("check_points") or []
        out.append({
            "index": i,
            "kind": item.get("kind"),
            "division": item.get("division"),
            "key_process": item.get("key_process"),
            "check_points": points[:8],
        })
    return out


def _normalize_missing(value: Any) -> list[str]:
    allowed = {
        "key_process", "acceptance_target", "acceptance_type",
        "project_scope", "time", "participants", "result", "evidence",
    }
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        v = _clean(item, 40)
        if v in allowed and v not in out:
            out.append(v)
    return out


def _float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
