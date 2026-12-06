
from __future__ import annotations

import asyncio
import json
import logging
import re
from weakref import WeakValueDictionary
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable

from sqlalchemy import delete, func, select, text as sql_text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_draft import (
    AgentConversationDraft,
    AgentConversationMemory,
    AgentConversationMessage,
    AgentDraft,
    AgentTurnReceipt,
)
from app.models.document import Document, DocStatus
from app.models.hazard import Hazard, HazardStatus
from app.models.parallel import ParallelInspection
from app.models.security_audit import SecurityAudit
from app.models.user import Project, User
from app.models.work_record import WorkRecord, WorkRecordStatus
from app.services import agent_reply_variants
from app.services import agent_request_plan, form_contracts, model_gateway, provform_schema, record_field_spec
from app.services import multi_image_split, split_record_confirm
from app.services.agent_context import (
    append_context_message,
    extract_explicit_message_facts,
    extract_user_facts,
    merge_user_facts,
)
from app.services import acceptance_checklists
from app.services.period_report_service import doc_type_for
from app.services.record_fields import project_fields
from app.services.time_normalization import parse_local_datetime

logger = logging.getLogger(__name__)
_projection_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


RECORD_TYPES = tuple(agent_request_plan.RECORD_TYPES) + ("待定",)


PROVFORM_CHOICES = (
    ("gd_b_212_pangzhan", "旁站监理记录"),
    ("gd_b_213_pingxing", "平行检验记录"),
    ("gd_b_214_xunshi", "巡视检查记录"),
    ("gd_b_215_tongzhi", "监理工程师通知单"),
    ("acceptance_record", "验收记录"),
    ("gd_b_220_rizhi", "监理日志"),
    ("jianli_riji", "监理日记"),
    ("gd_b_221_yuebao", "监理月报"),
    ("gd_b_219_cailiao", "材料台账"),
    ("gdaq_30306_weida", "危大工程巡视记录"),
    ("anquan_jianli_rizhi", "安全监理日志"),
)




_PAGE_ALIASES = {
    "工作记录": "/pages/work/index",
    "记录": "/pages/work/index",
    "巡视记录": "/pages/work/index",
    "验收记录": "/pages/work/index",
    "旁站记录": "/pages/work/index",
    "见证记录": "/pages/work/index",
    "隐患": "/pages/hazards/index",
    "隐患列表": "/pages/hazards/index",
    "隐患识别": "/pages/hazards/index",
    "文书": "/pages/documents/index",
    "文书列表": "/pages/documents/index",
    "监理文书": "/pages/documents/index",
    "文书审批": "/pages/documents/index",
    "台账": "/pages/documents/index?tab=ledger",
    "查看台账": "/pages/documents/index?tab=ledger",
    "工作台": "/pages/agent/index",
    "待办": "/pages/todo/index",
    "待办任务": "/pages/todo/index",
    "任务": "/pages/todo/index",
    "看板": "/pages/dashboard/index",
    "资料库": "/pages/kb/index",
    "知识库": "/pages/kb/index",
    "我的知识库": "/pages/kb/index",
    "我的资料库": "/pages/kb/index",
    "知识库管理": "/pages/kb/index",
    "资料库管理": "/pages/kb/index",
    "规范查询": "/pages/knowledge/index",
    "拍照识别": "/pages/capture/index",
    "拍照": "/pages/capture/index",
    "AI隐患识别": "/pages/capture/index?mode=hazard",
    "我的": "/pages/mine/index",
    "省统表": "/pages/record-form/choose",
    "平行检验": "/pages/parallel/index",
}


@dataclass
class ToolContext:


    db: AsyncSession
    user: User
    project_id: int | None = None
    project: Project | None = None
    message: str = ""


    material: str = ""





    images: list[str] = field(default_factory=list)


    image_signals: list[dict] = field(default_factory=list)

    conversation_id: str | None = None

    attachment_ids: list[int] = field(default_factory=list)

    # 本轮已执行成功的附件读取工具所读取的 attachment id；提案来源校验用。
    read_attachment_ids: set[int] = field(default_factory=set)


    turn: dict = field(default_factory=dict)


Handler = Callable[[ToolContext, dict], Awaitable[dict]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    desc: str
    params: dict[str, str]
    permission: str | None
    risk: str
    handler: Handler
    examples: tuple[str, ...] = field(default_factory=tuple)
    # 复杂参数（数组/嵌套对象）直接给 JSON Schema；简单工具仍用 params 自动生成。
    input_schema: dict[str, Any] | None = None
    # 并发元数据：只读工具可并行；写/提案工具必须独占。
    concurrency_safe: bool = False
    # 工具输出约定；runtime 在结果进历史前校验，失败回灌 INVALID_TOOL_OUTPUT。
    output_schema: dict[str, Any] | None = None






def _ok(reply: str, **kw) -> dict:
    base = {"ok": True, "reply": reply, "card": None, "cards": [], "actions": [],
            "need_more": [], "options": {}, "undo": None, "data": {}, "citations": []}
    base.update(kw)
    return base


def _invalid(code: str, message: str) -> dict:
    return {"ok": False, "reply": message, "error": {"code": code, "message": message}}


def _cite(index: int, kind: str, title: str, *, sub: str = "", snippet: str = "",
          target: str | None = None, ref_id: Any = None) -> dict:

    return {"index": index, "kind": kind, "title": title, "sub": sub,
            "snippet": snippet, "target": target, "ref_id": ref_id}


def _draft_context_version(args: dict | None, orig_args: dict | None = None) -> int:

    for source in (args, orig_args):
        ctx = (source or {}).get("_context") if isinstance(source, dict) else None
        if isinstance(ctx, dict):
            try:
                return int(ctx.get("version") or 0)
            except (TypeError, ValueError):
                return 0
    return 0


_PURPOSE_ONLY_WORDS = (
    "工作记录", "记录工作", "记录一下", "记一下", "一条", "记录", "工作",
    "帮我", "给我", "请", "整理", "生成", "创建", "新建", "今天", "现场", "的", "吧",
)



_PLACEHOLDER_WORDS = (
    "日常", "常规", "例行", "今天", "今日", "现在", "一次", "现场",
    "记录", "工作", "一下", "帮我", "给我", "请", "整理", "生成", "创建", "新建", "的", "吧",
)


def _content_is_placeholder(text: str, record_type: str) -> bool:

    rest = str(text or "")
    if not rest.strip():
        return True
    from app.services.agent_request_plan import RECORD_TYPES as _TYPE_SPECS

    aliases = [record_type] if record_type else []
    config = _TYPE_SPECS.get(record_type) or {}
    aliases.extend(config.get("aliases") or ())
    for alias in sorted({str(a) for a in aliases if a}, key=len, reverse=True):
        rest = rest.replace(alias, "")
    for word in sorted(_PLACEHOLDER_WORDS, key=len, reverse=True):
        rest = rest.replace(word, "")
    return not rest.strip()

def is_purpose_only(text: str) -> bool:

    rest = str(text or "").strip()
    if not rest:
        return False
    for word in sorted(_PURPOSE_ONLY_WORDS, key=len, reverse=True):
        rest = rest.replace(word, "")
    return not rest.strip()


def _need_more(missing: list[str], reply: str = "",
               options: dict[str, list[str]] | None = None) -> dict:

    if not reply:
        labels = [str(x) for x in (missing or [])]
        if labels:
            reply = agent_reply_variants.missing_field_ask(labels[0], 0)
        else:
            reply = "请补充缺失信息。"
    return {"ok": False, "reply": reply, "card": None, "cards": [], "actions": [],
            "need_more": missing, "options": {}, "undo": None, "data": {}, "citations": []}


def _parse_json_object(raw: str) -> dict | None:

    if not raw:
        return None
    txt = raw.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        data = json.loads(txt)
        return data if isinstance(data, dict) else None
    except (TypeError, ValueError):
        pass
    start, end = txt.find("{"), txt.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(txt[start:end + 1])
            return data if isinstance(data, dict) else None
        except (TypeError, ValueError):
            return None
    return None


async def _llm_json(prompt: str, system: str, temperature: float = 0.2) -> dict | None:

    try:
        raw, _cfg = await model_gateway.chat_completion(
            [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            temperature=temperature,
            response_format={"type": "json_object"},
        )
    except Exception as exc:
        logger.warning("agent LLM 调用失败: %s", type(exc).__name__)
        return None
    return _parse_json_object(raw)


async def _audit(db: AsyncSession, user: User, action: str, detail: dict) -> None:
    db.add(SecurityAudit(
        user_id=user.id,
        username=user.username,
        action=action,
        detail=json.dumps(detail, ensure_ascii=False),
    ))
    await db.flush()


def _norm_record_type(value: Any) -> str | None:

    raw = str(value or "").strip()
    if not raw:
        return None
    canonical = agent_request_plan.canonical_record_type(raw)
    if canonical:
        return canonical
    for t in RECORD_TYPES:
        if t in raw:
            return t
    return None


def _parse_date(value: Any) -> date | None:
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




_CN_DIGIT_MAP = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
                 "六": 6, "七": 7, "八": 8, "九": 9}
_CN_TIME_RE = re.compile(
    r"([零一二两三四五六七八九十]{1,3})点(半|一刻|三刻|([零一二三四五六七八九十]{1,3})分?)?"
)
_PM_HINTS = ("下午", "晚上", "傍晚", "晚")


def _cn_num_to_int(text: str) -> int | None:

    if not text:
        return None
    if text == "十":
        return 10
    if "十" in text:
        left, _, right = text.partition("十")
        if (left and left not in _CN_DIGIT_MAP) or (right and right not in _CN_DIGIT_MAP):
            return None
        return ( _CN_DIGIT_MAP.get(left, 1) if left else 1) * 10 + (_CN_DIGIT_MAP.get(right, 0) if right else 0)
    if len(text) == 1 and text in _CN_DIGIT_MAP:
        return _CN_DIGIT_MAP[text]
    return None


def _cn_time_sub(match: "re.Match[str]") -> str:
    hour = _cn_num_to_int(match.group(1))
    if hour is None or hour > 24:
        return match.group(0)
    tail = match.group(2) or ""
    if tail == "半":
        minute = 30
    elif tail == "一刻":
        minute = 15
    elif tail == "三刻":
        minute = 45
    else:
        minute = (_cn_num_to_int(match.group(3)) if match.group(3) else 0) or 0
    return f"{hour}:{minute:02d}"


def _normalize_time_text(raw: str) -> str:

    text = _CN_TIME_RE.sub(_cn_time_sub, raw)
    text = re.sub(r"(\d{1,2})点(\d{1,2})分?", lambda m: f"{m.group(1)}:{m.group(2)}", text)
    text = re.sub(r"(\d{1,2})点半", lambda m: f"{m.group(1)}:30", text)
    text = re.sub(r"(\d{1,2})点(?![:：\d])", lambda m: f"{m.group(1)}:00", text)
    return text


def _parse_time(value: Any, base: date | None = None) -> datetime | None:

    anchor = base or datetime.now().date()
    return parse_local_datetime(value, anchor)


def _parse_time_range(raw: Any, base: date | None = None) -> tuple[datetime | None, datetime | None]:

    if raw in (None, ""):
        return None, None
    text = str(raw).strip()
    parts = re.split(r"\s*(?:到|至|~|～|—|-)\s*", text)
    if len(parts) == 2:
        start = _parse_time(parts[0], base)
        end = _parse_time(parts[1], base)
        if start and end:
            if end <= start:
                end += timedelta(hours=12)
            return start, end
    norm = _normalize_time_text(text)
    matches = re.findall(r"(\d{1,2})\s*[:：]\s*(\d{1,2})", norm)
    if len(matches) >= 2:
        start = _parse_time(f"{matches[0][0]}:{matches[0][1]}", base)
        end = _parse_time(f"{matches[1][0]}:{matches[1][1]}", base)
        if start and end:
            if end <= start:
                end += timedelta(hours=12)
            return start, end
    single = _parse_time(text, base)
    return single, None





_SKIP_HINTS = ("跳过", "不用补", "不必", "不用了", "略过", "算了",
               "不补充", "都填了", "不缺", "没有补充", "无照片", "不拍照")



_COLLECT_HINTS = frozenset({"跳过", "直接创建", "先这样"})


def _wants_collect(message: str) -> bool:

    text = (message or "").strip()
    return any(h in text for h in _COLLECT_HINTS)





_NO_ISSUE_HINTS = ("符合要求", "无异常", "没有发现问题", "没有问题", "无问题",
                   "一切正常", "无隐患", "正常")


def _backfill_no_issue(message: str) -> str:

    text = (message or "").strip()
    if not text:
        return ""
    for h in _NO_ISSUE_HINTS:
        if h in text:
            return h
    return ""


_ACCEPTANCE_OK_RE = re.compile(r"验收[^，。；,;\n]{0,10}(?:符合|合格|通过)")
_ACCEPTANCE_NEG_RE = re.compile(
    r"验收[^，。；,;\n]{0,10}(?:不|未|没)[^，。；,;\n]{0,6}(?:符合|合格|通过)")


def _acceptance_confirmed(message: str) -> bool:

    text = str(message or "")
    if _ACCEPTANCE_NEG_RE.search(text):
        return False
    return bool(_ACCEPTANCE_OK_RE.search(text))


def _wants_skip(message: str) -> bool:
    text = (message or "").strip()
    return any(h in text for h in _SKIP_HINTS)











_WRITE_THROUGH_HINTS = (
    "写入正式记录", "写入验收记录", "写入工作记录", "请写入", "直接写入",
    "写入记录", "写进记录", "正式写入",
    "直接建档", "直接保存记录",

    "补充到", "写进", "加进", "填进", "补进",


    "整理到工作记录", "整理成工作记录", "整理到记录", "整理成记录",
    "整理成旁站记录", "整理成验收记录", "整理成巡视记录", "整理成见证记录",
    "生成工作记录", "就按这些整理", "按这些整理",
)
_SHORT_CONCLUSIONS = ("合格", "不合格", "待整改")


def wants_write_through(message: str) -> bool:

    text = (message or "").strip()
    if not text or any(q in text for q in ("？", "?", "吗", "呢")):
        return False
    return any(h in text for h in _WRITE_THROUGH_HINTS)


def _turn_value(ctx: "ToolContext", key: str) -> Any:

    turn = getattr(ctx, "turn", None)
    if isinstance(turn, dict) and turn:
        return turn.get(key)
    return None


def turn_kind(ctx: "ToolContext") -> str:
    return str(_turn_value(ctx, "kind") or "")


def _has_turn(ctx: "ToolContext") -> bool:

    from app.services.agent_request_plan import has_turn_judgement

    return has_turn_judgement(getattr(ctx, "turn", None))


def wants_write_through_ctx(ctx: "ToolContext") -> bool:

    if _has_turn(ctx):
        return bool(_turn_value(ctx, "write_now"))
    return wants_write_through(ctx.message or "")


def stop_optional_ctx(ctx: "ToolContext") -> bool:

    if _has_turn(ctx):
        return bool(_turn_value(ctx, "stop_optional"))
    kind = turn_kind(ctx)
    if kind:
        return kind == "control"
    return _wants_skip(ctx.message or "")


def short_conclusion(message: str) -> str:

    text = (message or "").strip()
    return text if text in _SHORT_CONCLUSIONS else ""











_EXTRA_ARG = "extra_fields"


def assist_fields(record_type: str, is_weida: bool = False) -> list[dict]:

    form = record_field_spec.form_for_record_type(record_type or "", is_weida)
    return record_field_spec.ask_fields(form) if form else []


def _field_slot(field: dict) -> str:

    return str(field.get("canonical") or field.get("key") or "")


def _key_to_canonical(form: str) -> dict[str, str]:

    fields = record_field_spec.FORMS.get(form, {}).get("fields") or []
    mapping: dict[str, str] = {}
    for f in fields:
        key, canon = f.get("key"), f.get("canonical")
        if key and canon and str(key) != str(canon):
            mapping[str(key)] = str(canon)
    return mapping


def normalize_extra_fields(args: dict, form: str | None) -> dict:

    extra = args.get(_EXTRA_ARG)
    if not isinstance(extra, dict) or not extra:
        return args
    mapping = _key_to_canonical(form or "")
    out: dict[str, Any] = {}
    for k, v in extra.items():
        if not str(v if v is not None else "").strip():
            continue
        canon = mapping.get(str(k), str(k))
        if canon not in out:
            out[canon] = v
    new_args = dict(args)
    new_args[_EXTRA_ARG] = out
    return new_args


def _field_value(args: dict, field: dict) -> str:

    arg = field.get("arg")
    if arg:
        return str(args.get(arg) or "").strip()
    extra = args.get(_EXTRA_ARG)
    if isinstance(extra, dict):
        slot = _field_slot(field)
        v = extra.get(slot)
        if not str(v if v is not None else "").strip():
            key = field.get("key")
            if key:
                v = extra.get(str(key))
        return str(v if v is not None else "").strip()
    return ""


def _set_field_value(args: dict, field: dict, value: str) -> dict:

    out = dict(args)
    arg = field.get("arg")
    if arg:
        out[arg] = value
        return out
    extra = dict(out.get(_EXTRA_ARG) or {})
    slot = _field_slot(field)

    key = field.get("key")
    if key and str(key) != slot:
        extra.pop(str(key), None)
    extra[slot] = value
    out[_EXTRA_ARG] = extra
    return out


def apply_canonical_form_fields(args: dict, form: str | None) -> dict:

    if not form:
        return args
    out = dict(args or {})
    for field in record_field_spec.fields_of(form):
        canonical = str(field.get("canonical") or "")
        if not canonical or canonical not in out:
            continue
        value = str(out.get(canonical) if out.get(canonical) is not None else "").strip()
        if value and not _field_value(out, field):
            out = _set_field_value(out, field, value)
    return out


def apply_explicit_user_facts(
    args: dict,
    facts: list[dict[str, Any]] | None,
    form: str | None,
) -> dict:

    out = dict(args or {})
    fields = record_field_spec.fields_of(form) if form else []
    for fact in facts or []:
        if not isinstance(fact, dict) or fact.get("source") != "user_message_deterministic":
            continue
        canonical = str(fact.get("field") or "").strip()
        value = str(fact.get("value") if fact.get("value") is not None else "").strip()
        if not canonical or not value:
            continue
        out[canonical] = value
        field = next((item for item in fields if (
            str(item.get("canonical") or "") == canonical
            or str(item.get("arg") or "") == canonical
        )), None)
        if field:
            out = _set_field_value(out, field, value)
    return out


def extra_values(args: dict) -> dict:

    extra = args.get(_EXTRA_ARG)
    if not isinstance(extra, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in extra.items():
        if str(v if v is not None else "").strip():
            out[str(k)] = v
    return out


def _control_for_field(field: dict) -> str:

    table_type = str(field.get("table_type") or "")
    canonical = str(field.get("canonical") or "")
    if record_field_spec.options_for(field):
        return "select"
    if "日期时间" in table_type or ("时间" in table_type and "日期" not in table_type):
        return "datetime"
    if "日期" in table_type:
        return "date"
    if "数字" in table_type or "数量" in table_type:
        return "number"
    if canonical in ("problems", "treatment", "content", "station_content", "station_process",
                     "acceptance_basis", "acceptance_content", "remark", "work_content"):
        return "textarea"
    if "长" in table_type:
        return "textarea"
    return "text"


def field_view(field: dict, value: str = "") -> dict:
    canonical = str(field.get("canonical") or field.get("key") or "")
    label = str(field.get("label") or canonical)
    control = _control_for_field(field)
    return {
        "name": canonical,
        "key": str(field.get("key") or canonical),
        "canonical": canonical,
        "definition_source": "record_field_spec",
        "label": label,
        "control": control,
        "required": bool(field.get("required")),
        "value": value,
        "options": record_field_spec.options_for(field),
        "placeholder": f"请输入{label}" if control in ("text", "number", "datetime") else "",
        "hint": record_field_spec.QUESTION_OVERRIDES.get(canonical, ""),
        "section": str(field.get("section") or ""),
    }


def missing_field_views(args: dict, form: str | None) -> list[dict]:

    if not form:
        return []
    views: list[dict] = []
    for field in record_field_spec.ask_fields(form):
        if field.get("canonical") in ("start_time", "end_time"):
            filled = _time_filled(args, field)
        else:
            filled = bool(_field_value(args, field))
        if not filled:
            views.append(field_view(field))
    views.sort(key=lambda item: 0 if item["required"] else 1)
    return views


def filled_field_views(args: dict, form: str | None) -> list[dict]:

    if not form:
        return []
    out: list[dict] = []
    for field in record_field_spec.ask_fields(form):
        value = _field_value(args, field)
        if not value and field.get("canonical") in ("start_time", "end_time"):
            value = str(args.get("inspection_time") or "")
        if value:
            out.append({"label": str(field.get("label") or field.get("canonical") or ""), "value": value})
    return out


def apply_form_values(args: dict, form: str | None, values: dict | None) -> dict:

    out = dict(args or {})
    if not isinstance(values, dict):
        return out
    lookup: dict[str, dict] = {}
    for field in record_field_spec.fields_of(form) if form else []:
        for key in (field.get("canonical"), field.get("key"), field.get("arg"),
                    field.get("label"), field.get("raw_label")):
            if key:
                lookup.setdefault(str(key), field)
    for name, raw in values.items():
        value = str(raw if raw is not None else "").strip()
        if not value:
            continue
        key = str(name)
        if key == "record_type":
            out["record_type"] = value
            continue
        field = lookup.get(key)
        if field:
            out = _set_field_value(out, field, value)
        else:
            out[key] = value
    return out







_ACCEPT_CANDS_KEY = "_accept_cands"
_ACCEPT_CANDS_ORDER = "_accept_cands_order"
_ACCEPT_FORM_CACHE: dict | None = None

_ACCEPTANCE_TYPES = (
    "隐蔽工程", "检验批", "进场验收",
    "分项工程验收", "分部工程验收", "单位工程验收",
    "竣工验收", "预验收", "分项分部",
)





_ACCEPTANCE_INFER = [
    ("隐蔽工程", "隐蔽工程"),
    ("检验批", "检验批"),
    ("进场验收", "进场验收"),
    ("材料进场", "进场验收"),
    ("材料验收", "进场验收"),
    ("构配件", "进场验收"),
    ("分项工程", "分项工程验收"),
    ("子分部", "分部工程验收"),
    ("分部工程", "分部工程验收"),
    ("单位工程", "单位工程验收"),
    ("竣工预验收", "预验收"),
    ("预验收", "预验收"),
    ("竣工验收", "竣工验收"),




    ("钢筋", "隐蔽工程"),
    ("预埋", "隐蔽工程"),
    ("防水", "隐蔽工程"),
    ("回填", "隐蔽工程"),
    ("垫层", "隐蔽工程"),
    ("桩基", "隐蔽工程"),
    ("管道", "隐蔽工程"),
    ("模板", "检验批"),
    ("混凝土", "检验批"),
    ("砌体", "检验批"),
    ("抹灰", "检验批"),
    ("路基", "检验批"),
    ("基层", "检验批"),
]


def _infer_acceptance_type(text: str) -> str:

    t = str(text or "")
    if not t:
        return ""
    for kw, kind in _ACCEPTANCE_INFER:
        if kw in t:
            return kind
    return ""








def _aat_find_entry(division: str, keyproc: str):

    from app.services import acceptance_ask_together as _aat
    return _aat.find_entry(division, keyproc)


def _aat_already_asked(args: dict | None, match: dict | None) -> bool:

    asked = (args or {}).get("_acceptance_asked")
    if not (asked and isinstance(asked, dict) and match):
        return False
    return (str(asked.get("div") or "") == str(match.get("div") or "")
            and str(asked.get("item") or "") == str(match.get("item") or ""))


async def _aat_aggregate_reply(items, user_reply):
    from app.services import acceptance_ask_together as _aat
    return await _aat.aggregate_reply(items, user_reply)


def _aat_generate_conclusion(aggregated):
    from app.services import acceptance_ask_together as _aat
    return _aat.generate_conclusion(aggregated)


def _aat_generate_self_check_conclusion(aggregated):
    from app.services import acceptance_ask_together as _aat
    return _aat.generate_self_check_conclusion(aggregated)


def _set_field_persist(orig_args: dict, args: dict, field: dict, value: str) -> dict:

    args = _set_field_value(args, field, value)
    arg = field.get("arg")
    if arg:
        orig_args[arg] = value
    else:
        extra = dict(orig_args.get(_EXTRA_ARG) or {})
        extra[_field_slot(field)] = value
        orig_args[_EXTRA_ARG] = extra
    return args


def _looks_like_reply(text: str) -> bool:

    if not text:
        return False
    cues = ("符合", "不符合", "不适用", "合格", "不合格", "无异常", "无问题",
            "没问题", "已", "都", "全部", "均", "通过", "正常", "一致", "满足",
            "达到", "ok", "OK", "可以", "验收合格")
    if any(c in text for c in cues):
        return True
    if re.search(r"[①②③④⑤⑥⑦⑧⑨⑩]", text):
        return True
    request_cues = ("记一条", "新建", "创建", "帮我记", "我要记", "记录一条", "再记一条")
    if any(r in text for r in request_cues):
        return False
    return True


def _acceptance_type_from_entry(entry: dict) -> str:

    s = f"{entry.get('分部工程', '')} {entry.get('关键工序_关键部位', '')}"
    if any(k in s for k in ("进场", "材料", "设备", "构配件")):
        return "进场验收"
    if "隐蔽" in s:
        return "隐蔽工程"

    return ""


_INQUIRY_CONTENT_MARKERS = ("是否", "这项符合吗", "符合吗？", "符合吗?", "吗？", "吗?")
_ACCEPTANCE_CONCLUSION_MARKERS = ("—— 符合", "—— 不符合", "—— 不适用")


def _is_inquiry_style_content(text) -> bool:

    s = str(text or "").strip()
    if not s:
        return False
    if any(m in s for m in _ACCEPTANCE_CONCLUSION_MARKERS):
        return False
    return any(m in s for m in _INQUIRY_CONTENT_MARKERS)


def _rule_aggregate_acceptance(items: list[str], reply_text: str) -> list[dict] | None:

    s = str(reply_text or "").strip()
    if not s or not items:
        return None
    if re.search(r"不符合|不合格|不通过|有问题|异常|整改", s):
        return None
    if re.search(r"都符合|全部符合|均符合|全都符合|都合格|全部合格|都行|没问题|"
                 r"无异常|符合要求|可以|通过|OK|ok", s):
        return [{"item_index": i, "conclusion": "符合", "note": ""}
                for i in range(1, len(items) + 1)]
    return None


def _build_acceptance_content(entry: dict, aggregated: list[dict]) -> str:

    originals = entry.get("验收要点_原文") or []
    n = len(aggregated)
    head = (f"【{entry.get('分部工程', '')} — {entry.get('关键工序_关键部位', '')}】"
            f"验收内容（共 {n} 项，系统按询问项逐项归集）：")
    lines = [head]
    for a in aggregated:
        idx = a.get("item_index")
        orig = (originals[idx - 1]
                if isinstance(idx, int) and 1 <= idx <= len(originals) else f"第{idx}项")
        note = (f"（{a.get('note') or ''}）" if a.get("note") else "")
        lines.append(f"{idx}、{orig} —— {a.get('conclusion')}{note}")
    return "\n".join(lines)


def _acceptance_content_field() -> dict | None:

    global _ACCEPT_FORM_CACHE
    if _ACCEPT_FORM_CACHE is None:
        form = record_field_spec.FORMS.get("acceptance_record") or {}
        _ACCEPT_FORM_CACHE = form.get("fields") or []
    for f in _ACCEPT_FORM_CACHE:
        if f.get("canonical") == "acceptance_content":
            return f
    return None


def _acceptance_type_field() -> dict | None:

    global _ACCEPT_FORM_CACHE
    if _ACCEPT_FORM_CACHE is None:
        form = record_field_spec.FORMS.get("acceptance_record") or {}
        _ACCEPT_FORM_CACHE = form.get("fields") or []
    for f in _ACCEPT_FORM_CACHE:
        if f.get("canonical") == "acceptance_type":
            return f
    return None


def _acceptance_candidates(query: str, limit: int = 4,
                           prefer_kind: str | None = None) -> list[dict]:

    if prefer_kind:
        return acceptance_checklists.search(query or "", limit=limit, prefer_kind=prefer_kind)
    hits = acceptance_checklists.search(query or "", limit=100)
    if not hits:
        return []
    tail = limit // 2
    fang = [h for h in hits if h["kind"] == "房建"][: max(tail, 1)]
    shi = [h for h in hits if h["kind"] == "市政"][: max(tail, 1)]
    out: list[dict] = []
    for i in range(max(len(fang), len(shi))):
        if i < len(fang):
            out.append(fang[i])
        if i < len(shi):
            out.append(shi[i])
    return out[:limit]


def _acceptance_query(section: str, content: str, location: str, message: str) -> str:

    pieces = [x for x in (section, content, location) if str(x or "").strip()]
    if pieces:
        return " ".join(str(p).strip() for p in pieces).strip()
    text = str(message or "").strip()
    for lead in ("记一条", "新建一条", "帮我记", "我要记", "记录一条"):
        if text.startswith(lead):
            text = text[len(lead):].strip()
            break

    lead_re = re.compile(r"^(?:验收|检验|检查|巡查|巡视|隐蔽|关键工序|工序|部位)(?:[：:，,、\s]*)?")
    for _ in range(3):
        text = lead_re.sub("", text, count=1).strip()
        if not text or not lead_re.match(text):
            break
    return text[:80]


def _acceptance_resolve(value: Any, cands: list[dict] | None = None) -> dict | None:

    v = str(value if value is not None else "").strip()
    if not v:
        return None
    cands = list(cands or [])

    m0 = re.match(r"^\s*[\[\(（]?\s*(房建|市政)\s*[\]\)）]?\s*", v)
    v_pref = m0.group(1) if m0 else None
    if m0:
        v = v[m0.end():].strip()

    m = re.fullmatch(r"(?:第)?(\d{1,3})(?:条|项)?", v)
    if m:
        idx = int(m.group(1))
        if v_pref:
            sub = [c for c in cands if c.get("kind") == v_pref]
            if 1 <= idx <= len(sub):
                return sub[idx - 1]
            return None
        if 1 <= idx <= len(cands):
            return cands[idx - 1]
        return None

    m2 = re.match(r"^\s*(\d{1,3})\s*[.、．)\]]?\s*(.*)$", v)
    if m2:
        idx, rest = int(m2.group(1)), m2.group(2).strip()
        if 1 <= idx <= len(cands):
            cand = cands[idx - 1]

            if v_pref and cand.get("kind") != v_pref:
                sub = [c for c in cands if c.get("kind") == v_pref]
                if 1 <= idx <= len(sub):
                    return sub[idx - 1]
            return cand or None
        return None

    direct = acceptance_checklists.strong_match(v)
    if direct:
        return direct
    hits = acceptance_checklists.search(v, limit=5)
    for h in hits:
        if h["item"] == v or v in h["points"] or h["points"] == v:
            return h
    if len(hits) == 1:
        return hits[0]
    return None


def _acceptance_resolve_candidates(value: Any) -> dict | None:

    v = str(value if value is not None else "").strip()
    if not v:
        return None
    return _acceptance_resolve(v.split("（")[0])


def _acceptance_hide_candidates(args: dict, cands: list[dict]) -> dict:

    out = dict(args)
    order = [str(c.get("item") or "") for c in cands]
    out[_ACCEPT_CANDS_KEY] = {
        str(c.get("item") or ""): {
            "kind": str(c.get("kind") or ""),
            "no": str(c.get("no") or ""),
            "unit": str(c.get("unit") or ""),
            "div": str(c.get("div") or ""),
            "points": str(c.get("points") or ""),
        }
        for c in cands
    }
    out[_ACCEPT_CANDS_ORDER] = order
    return out


def _acceptance_cands_from_args(args: dict) -> list[dict]:

    meta = args.get(_ACCEPT_CANDS_KEY) or {}
    order = args.get(_ACCEPT_CANDS_ORDER) or []
    if not isinstance(meta, dict) or not isinstance(order, list):
        return []
    out: list[dict] = []
    for item in order:
        m = meta.get(str(item))
        if isinstance(m, dict) and m.get("points"):
            out.append({
                "no": str(m.get("no") or ""),
                "div": str(m.get("div") or ""),
                "item": str(item),
                "points": str(m.get("points") or ""),
            })
    return out



_PROJECT_KIND_WORDS = {
    "市政": ("市政", "道路", "桥梁", "隧道", "盾构", "管廊", "轨道", "道桥",
             "管网", "管线", "排水", "供水", "燃气", "路灯", "污水处理", "水厂",
             "绿化带", "人行道", "广场", "园建", "雨污", "海绵城市", "交通"),
    "房建": ("住宅", "小区", "大厦", "楼", "厂房", "公寓", "宿舍", "学校",
             "医院", "商场", "酒店", "公建", "写字楼", "塔楼", "裙房", "地下车库",
             "幼儿园", "图书馆", "体育馆", "养老"),
}


def _project_kind_from(project) -> str | None:

    if project is not None:
        explicit = str(getattr(project, "eng_type", "") or "").strip()
        if explicit in ("房建", "市政"):
            return explicit
    pname = ""
    if project is not None:
        pname = " ".join(x for x in (
            str(getattr(project, "name", "") or ""),
            str(getattr(project, "description", "") or ""),
        ) if x)
    if not pname.strip():
        return None
    score: dict[str, int] = {}
    for kind, words in _PROJECT_KIND_WORDS.items():
        score[kind] = sum(1 for w in words if w in pname)
    if score.get("市政", 0) > 0 and score["市政"] > score.get("房建", 0):
        return "市政"
    if score.get("房建", 0) > 0 and score["房建"] > score.get("市政", 0):
        return "房建"

    return None


def _kind_from_text(text: str) -> str | None:

    t = str(text or "")
    if not t.strip():
        return None
    score: dict[str, int] = {}
    for kind, words in _PROJECT_KIND_WORDS.items():
        score[kind] = sum(1 for w in words if w in t)
    if score.get("市政", 0) > score.get("房建", 0):
        return "市政"
    if score.get("房建", 0) > score.get("市政", 0):
        return "房建"
    return None


def _acceptance_prefer_kind(ctx) -> str | None:

    return _project_kind_from(ctx.project) or _kind_from_text(
        " ".join(x for x in (str(ctx.message or ""), str(ctx.material or "")) if x)
    )


def _time_filled(args: dict, field: dict) -> bool:

    arg = field.get("arg")
    if arg and str(args.get(arg) or "").strip():
        return True
    return bool(str(args.get("inspection_time") or "").strip())


def _is_weida(record_type: str, args: dict, message: str) -> bool:

    if str(args.get("hazard_type") or args.get("hazard_name") or "").strip():
        return True
    return (record_type == "巡视"
            and any(k in (message or "") for k in ("危大", "危险性较大")))


def ask_hint(draft_args: dict | None, missing: list | None) -> str:

    labels = [str(x) for x in (missing or [])]
    if not labels:
        return "无"
    record_type = _norm_record_type(str((draft_args or {}).get("record_type") or "")) or ""
    form = record_field_spec.form_for_record_type(
        record_type, _is_weida(record_type, draft_args or {}, ""))
    if not form:
        return "、".join(labels)
    lookup = record_field_spec.label_to_field(form)
    parts: list[str] = []
    for label in labels:
        field = lookup.get(label)
        if not field:
            parts.append(label)
        elif field.get("arg"):
            parts.append(f"{label} → 参数 {field['arg']}")
        else:
            slot = field.get("canonical") or field.get("key")
            parts.append(f'{label} → extra_fields["{slot}"]')
    return "；".join(parts)


def supplement_hits(extra: dict, draft_args: dict | None, missing: list | None) -> bool:

    labels = [str(x) for x in (missing or [])]
    if not labels or not extra:
        return False
    if any(str(k) in labels for k in extra):
        return True
    if _EXTRA_ARG in extra:
        return True
    record_type = _norm_record_type(str((draft_args or {}).get("record_type") or "")) or ""
    form = record_field_spec.form_for_record_type(
        record_type, _is_weida(record_type, draft_args or {}, ""))
    if not form:
        return False
    for f in record_field_spec.ask_fields(form):
        arg = f.get("arg")
        if arg and arg in extra and str(f.get("label")) in labels:
            return True
    return False


def refill_missing_from_message(args: dict, missing_labels: list | None,
                                message: str) -> dict | None:

    text = (message or "").strip()
    if not text or _wants_collect(text) or any(h in text for h in ("？", "?")):
        return None


    if any(h in text for h in ("已经说", "说过了", "不是说了", "怎么又", "又问")):
        return None




    from app.services.record_fields import is_instruction_only
    if is_instruction_only(text):
        return None


    if args.get("_acceptance_ask_state"):
        return None
    record_type = _norm_record_type(str(args.get("record_type") or "")) or ""
    form = record_field_spec.form_for_record_type(
        record_type, _is_weida(record_type, args, message))
    if not form:
        return None
    lookup = record_field_spec.label_to_field(form)
    for label in missing_labels or []:
        field = lookup.get(str(label))
        if not field:
            continue
        if field.get("canonical") in ("start_time", "end_time"):
            continue


        if field.get("canonical") in ("weather", "temperature"):
            continue




        if (str(field.get("canonical") or "").find("photo") >= 0
                or str(field.get("key") or "").find("photo") >= 0
                or "照片" in str(field.get("label") or "")):
            continue
        if _field_value(args, field):
            continue
        return _set_field_value(args, field, text[:120])
    return None








def _reconstruct_signals_from_material(material: str, n_images: int) -> list[dict]:

    from app.services.agent_vision_signals import parse_material_signals
    try:
        return parse_material_signals(material, n_images)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("material→signals 重建失败（降级为无信号）: %s", exc)
        return []


async def _maybe_handle_multi_image_split(ctx: "ToolContext", args: dict, orig_args: dict) -> dict | None:






    if args.get("_no_multi_split"):
        return None


    pending = args.get("_agent_pending_split")
    logger.info("[多图分组调试] 工具层入口: has_pending_split=%s pending_groups=%d args.record_type=%s images=%d is_confirm=%s",
                 bool(pending and pending.get("groups")),
                 len((pending or {}).get("groups") or []),
                 args.get("record_type"),
                 len(ctx.images or []),
                 multi_image_split.is_confirm(ctx.message))
    if isinstance(pending, dict) and pending.get("groups"):
        groups = [_group_from_dict(g) for g in pending["groups"]]
        if multi_image_split.is_confirm(ctx.message):
            logger.info("[多图分组调试] ✅ 确认轮 → 走 _create_split_records, %d groups", len(groups))
            return await _create_split_records(ctx, groups)
        logger.info("[多图分组调试] ⏳ 分组方案已带过来但本轮没说确认词(%r), 保持 need_more", ctx.message)
        return _split_need_more(groups)

    images = [str(u).strip() for u in (ctx.images or []) if str(u).strip()]
    if not images:
        return None
    signals = list(getattr(ctx, "image_signals", None) or [])




    if not signals and len(images) >= 2 and getattr(ctx, "material", None):
        recon = _reconstruct_signals_from_material(ctx.material, len(images))
        if recon:
            signals = recon
            try:
                ctx.image_signals = signals
            except Exception:
                pass

    if signals:
        groups = multi_image_split.group_images(images, signals)
        if len(groups) > 1:
            plan = {"groups": [_group_to_dict(g) for g in groups], "source": "vision"}
            args["_agent_pending_split"] = plan
            orig_args["_agent_pending_split"] = plan
            logger.info("[多图分组调试] vision分组写入 _agent_pending_split: %d groups, args has key=%s",
                         len(groups), "_agent_pending_split" in args)
            return _split_need_more(groups, getattr(ctx, "material", None), len(images))



    model_groups = _parse_model_image_groups(args.get("image_groups"), images, signals)
    if model_groups:
        if len(model_groups) <= 1:
            return None
        plan = {"groups": [_group_to_dict(g) for g in model_groups], "source": "model_watermark"}
        args["_agent_pending_split"] = plan
        orig_args["_agent_pending_split"] = plan
        logger.info("[多图分组调试] 首次分组写入 _agent_pending_split: %d groups, args has key after write=%s",
                     len(model_groups), "_agent_pending_split" in args)
        return _split_need_more(model_groups, getattr(ctx, "material", None), len(images))

    return None


def _norm_split_record_type(value) -> str | None:

    raw = str(value or "").strip()
    if not raw:
        return None
    canonical = _norm_record_type(raw)
    if canonical:
        return canonical
    alias = {
        "巡查": "巡视", "巡视检查": "巡视",
        "材料": "见证", "材料单据": "见证", "取样": "见证", "送检": "见证",
        "举牌": "验收", "隐蔽": "验收",
        "平行": "平行检验",
    }
    for k, v in alias.items():
        if k in raw:
            return v
    return "待定"


def _parse_model_image_groups(raw, images: list, signals: list | None = None) -> list | None:

    if not isinstance(raw, list) or not raw:
        return None
    buckets: dict[str, "multi_image_split.ImageGroup"] = {}
    order: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        rtype = _norm_split_record_type(item.get("record_type"))
        if not rtype:
            continue
        idxs = item.get("image_indices") or item.get("images") or []
        urls: list[str] = []
        for ix in idxs:
            if isinstance(ix, str) and ix.strip().lower().startswith("http"):
                u = ix.strip()
                if u:
                    urls.append(u)
                continue
            try:
                i = int(ix) - 1
            except (TypeError, ValueError):
                continue
            if 0 <= i < len(images):
                urls.append(images[i])
        urls = [u for u in urls if u]
        if not urls:
            continue
        grp = buckets.get(rtype)
        if grp is None:
            grp = multi_image_split.ImageGroup(record_type=rtype, images=[], hints=[], wm=[])
            buckets[rtype] = grp
            order.append(rtype)
        for u in urls:
            if u in grp.images:
                continue
            grp.images.append(u)
            wm = {}
            sig = None

            try:
                i = images.index(u)
                sig = (signals or [])[i] if i < len(signals or []) else None
            except (ValueError, IndexError):
                sig = None
            if isinstance(sig, dict):
                sig = dict(sig)


                tail: dict = {}
                raw_content = str(sig.get("content") or "")
                if raw_content and multi_image_split.looks_like_watermark_tail(raw_content):
                    cleaned, tail = multi_image_split.split_hint(raw_content)
                    if cleaned:
                        sig["content"] = cleaned
                for key, value in tail.items():
                    if not str(sig.get(key) or "").strip():
                        sig[key] = value
                wm = {
                    "section": str(sig.get("section") or "").strip(),
                    "taken_at": str(sig.get("taken_at") or "").strip(),
                    "project_name": str(sig.get("project_name") or "").strip(),
                    "weather": str(sig.get("weather") or "").strip(),
                    "person": str(sig.get("person") or sig.get("inspector") or "").strip(),

                    "contact": str(sig.get("contact") or "").strip(),
                    "location": str(sig.get("location") or "").strip(),
                    "org": str(sig.get("org") or "").strip(),
                }


                hint = multi_image_split.clean_hint(str(sig.get("content") or ""))
                if hint and hint not in grp.hints:
                    grp.hints.append(hint)
            grp.wm.append(wm)
    if not buckets:
        return None
    result = [buckets[r] for r in order if r != "待定"]
    if buckets.get("待定"):
        result.append(buckets["待定"])
    return result


def _group_to_dict(g: "multi_image_split.ImageGroup") -> dict:
    return {
        "record_type": g.record_type,
        "images": list(g.images),
        "hints": list(g.hints),
        "wm": [dict(x) for x in (g.wm or [])],
    }


def _group_from_dict(d: dict) -> "multi_image_split.ImageGroup":
    return multi_image_split.ImageGroup(
        record_type=str(d.get("record_type") or ""),
        images=[str(x) for x in (d.get("images") or [])],
        hints=[str(x) for x in (d.get("hints") or [])],
        wm=[dict(x) for x in (d.get("wm") or [])],
    )


def _split_need_more(groups, material: str | None = None, n_images: int = 0) -> dict:
    summary = multi_image_split.summarize(groups)






    lines: list[str] = []



    reply = ("已读到照片水印，日期、地点、部位等已自动填入记录栏位"
             "（具体值可在草稿中核对）。\n" + summary)




    try:
        _confirm = split_record_confirm.build_type_confirmation(
            groups, display=_split_record_display_name, stage="plan")
    except Exception:
        logger.debug("split type confirmation failed", exc_info=True)
        _confirm = ""
    if _confirm:
        reply += "\n\n" + _confirm
    return {
        "ok": False,
        "reply": reply,
        "card": None, "cards": [], "actions": [],
        "need_more": ["分组确认"],



        "chips": ["确认生成"],


        "ask_block": {"type": "multi_image_split", "summary": summary,
                      "watermark_lines": lines,
                      "type_confirmation": _confirm},
        "options": {}, "undo": None, "data": {},
    }


def _split_watermark_fields(wms: list) -> tuple:

    _DATE_PREFIX = re.compile(r"(\d{4})[.\-/年](\d{1,2})[.\-/月](\d{1,2})")



    _TIME_SUFFIX = re.compile(r"(\d{1,2})\s*[:：时]\s*(\d{2})")
    sections: list[str] = []
    dates: list = []
    start_dts: list[datetime] = []
    weather = ""
    persons: list[str] = []


    contacts: list[str] = []
    locations: list[str] = []
    orgs: list[str] = []
    for w in wms or []:
        if not isinstance(w, dict):
            continue
        s = str(w.get("section") or "").strip()
        if s and s not in sections:
            sections.append(s)
        t = str(w.get("taken_at") or "").strip()
        if t:

            dm = _DATE_PREFIX.search(t)
            p = _parse_date(dm.group(0) if dm else t)
            if p and p not in dates:
                dates.append(p)

            tm = _TIME_SUFFIX.search(t)
            if p and tm:
                hour, minute = int(tm.group(1)), int(tm.group(2))
                if hour <= 23 and minute <= 59:
                    try:
                        start_dts.append(datetime(p.year, p.month, p.day, hour, minute))
                    except ValueError:
                        pass
        wt = str(w.get("weather") or "").strip()
        if wt and not weather:
            weather = wt
        ps = str(w.get("person") or "").strip()
        if ps and ps not in persons:
            persons.append(ps)
        for bucket, key in ((contacts, "contact"), (locations, "location"), (orgs, "org")):
            val = str(w.get(key) or "").strip()



            if key == "location":
                val = multi_image_split.clean_location(val)
            if val and val not in bucket:
                bucket.append(val)
    section = " / ".join(sections) if sections else None
    rec_date = min(dates) if dates else datetime.now().date()
    return {
        "section": section,
        "date": rec_date,

        "start_dt": min(start_dts) if start_dts else None,
        "weather": weather or None,
        "persons": persons,
        "contacts": contacts,
        "locations": locations,
        "orgs": orgs,
    }




_SPLIT_RECORD_DISPLAY = {
    "巡视": "巡视检查记录",
    "旁站": "旁站监理记录",
    "验收": "验收记录",
    "见证": "见证取样记录",
    "平行检验": "平行检验记录",
}


def _split_record_display_name(rtype: str) -> str:
    return _SPLIT_RECORD_DISPLAY.get(rtype) or f"{rtype}记录"



_ROLE_ONLY_NAMES = {
    "监理", "监理员", "监理工程师", "专业监理工程师", "总监理工程师", "总监",
    "总监代表", "项目经理", "施工员", "安全员", "质检员", "取样员", "见证员",
    "甲方", "业主", "建设单位",
}


def _inspector_name(persons, fallback: str) -> str:

    for person in persons or ():
        name = str(person or "").strip()
        if name and name not in _ROLE_ONLY_NAMES and 2 <= len(name) <= 6:
            return name
    return str(fallback or "").strip()


async def _create_split_records(ctx: "ToolContext", groups: list) -> dict:

    created: list[tuple[str, WorkRecord, list[str]]] = []



    _mk = (ctx.message or "").strip()

    _project_name = str(getattr(getattr(ctx, "project", None), "name", "") or "").strip()

    _author_name = str(
        getattr(ctx.user, "real_name", "") or getattr(ctx.user, "username", "") or ""
    ).strip()
    for g in groups:
        rtype = g.record_type
        photos = [str(u).strip() for u in g.images if str(u).strip()]
        if not photos:
            continue
        is_witness = (rtype == "见证")


        wms = list(getattr(g, "wm", None) or [])
        wm_fields = _split_watermark_fields(wms)
        content = _split_content(
            g, rtype, project_name=_project_name, orgs=wm_fields["orgs"])




        acc_points = None
        acc_type = ""
        if rtype == "验收":
            try:
                acc_points = split_record_confirm.acceptance_points_for([g])
            except Exception:
                logger.debug("acceptance points for split record failed", exc_info=True)


            acc_src = " ".join(
                str(x or "") for x in (
                    (acc_points or {}).get("identified"),
                    (acc_points or {}).get("procedure"),
                    content,
                )
            )
            acc_type = _infer_acceptance_type(acc_src)



        _acc_ok = bool(rtype == "验收" and _acceptance_confirmed(_mk))
        acc_formal = ""
        if _acc_ok and acc_points:
            acc_formal = split_record_confirm.build_acceptance_content_from_points(acc_points)
            if acc_formal:
                acc_points["confirmed"] = True


        split_date = wm_fields["date"]
        rec = WorkRecord(
            record_type=rtype,
            status=WorkRecordStatus.DRAFT.value,
            creator_id=ctx.user.id,
            project_id=ctx.project_id,
            record_date=split_date,
            section=(wm_fields["section"][:128] if wm_fields["section"] else None),





            location=((" / ".join(wm_fields["locations"]))[:256] if wm_fields["locations"] else None),
            weather=(wm_fields["weather"][:16] if wm_fields["weather"] else None),
            inspection_photos=(None if is_witness else photos),
            witness_photos=(photos if is_witness else None),
            work_content=(content[:2000] if content else None),
            content_json={
                "source": "agent_multi_image_split",
                "photo_count": len(photos),
                "auto_classified": True,


                "watermark": [w for w in wms if isinstance(w, dict)],
                **({"watermark_person": wm_fields["persons"]} if wm_fields["persons"] else {}),

                **({"watermark_contact": wm_fields["contacts"]} if wm_fields["contacts"] else {}),
                **({"watermark_location": wm_fields["locations"]} if wm_fields["locations"] else {}),
                **({"watermark_org": wm_fields["orgs"]} if wm_fields["orgs"] else {}),

                **({"acceptance_points": acc_points} if acc_points else {}),

                **({"acceptance_content": acc_formal} if acc_formal else {}),

                **({"acceptance_type": acc_type} if acc_type else {}),


                **({"self_check_conclusion": "施工单位自检合格"} if rtype == "验收" else {}),


                **({"supervision_conclusion": "验收合格，同意进入下道工序。"}
                   if _acc_ok else {}),



                **({"inspector": _inspector_name(wm_fields["persons"], _author_name)}
                   if rtype in ("巡视", "旁站")
                   and _inspector_name(wm_fields["persons"], _author_name) else {}),


                **({"qa_onsite": "是", "self_check": "是"} if rtype == "旁站" else {}),
            },
        )



        start_dt = wm_fields.get("start_dt")
        if isinstance(start_dt, datetime):
            if rtype == "旁站":
                rec.station_start_time = start_dt
            else:
                rec.inspection_start_time = start_dt



        if rtype in ("巡视", "旁站"):
            prob = _backfill_no_issue(_mk)
            if prob and prob != str(getattr(rec, "problems", "") or "").strip():
                rec.problems = prob[:2000]
        ctx.db.add(rec)
        created.append((rtype, rec, photos))

    if not created:
        return _ok("没有可建的记录。")

    await ctx.db.flush()
    for rtype, rec, photos in created:
        await _audit(ctx.db, ctx.user, "agent_write", {
            "tool": "create_work_record", "entity": "work_record", "id": rec.id,
            "split": True, "record_type": rtype,
        })
    await ctx.db.commit()

    cards = [{
        "kind": "work_record", "id": rec.id, "title": _split_record_display_name(rtype),
        "sub": f"{len(photos)}张照片", "status": rec.status,
        "time": str(rec.record_date),
    } for rtype, rec, photos in created]

    lines = ["已按分组创建以下记录："]
    for rtype, rec, photos in created:
        lines.append(f"· {_split_record_display_name(rtype)} #{rec.id}（{len(photos)}张照片）")

    _loc_filled = sum(1 for _t, rec, _p in created if rec.location)
    lines.append(
        "施工部位、业务日期已按各张照片水印自动填入。"
        + (f"具体位置也已按水印自动填入（{_loc_filled}/{len(created)}条）。" if _loc_filled else "")
    )



    filled_by_type: dict[str, set[str]] = {}
    written_lines: list[str] = []
    for rtype, rec, _photos in created:
        cj = rec.content_json or {}
        filled = filled_by_type.setdefault(rtype, set())
        if rec.section:
            filled.add("section")
        if rec.location:
            filled.add("location")
        if rec.work_content:
            filled.update({"content", "work_content"})
        if rec.problems:
            filled.add("problems")
        if rec.treatment:
            filled.add("treatment")
        if rec.inspection_start_time or rec.station_start_time:
            filled.add("start_time")
        if rec.inspection_end_time or rec.station_end_time:
            filled.add("end_time")
        if rec.inspection_photos or rec.witness_photos:
            filled.add("photo")
        for key in ("acceptance_type", "acceptance_content",
                    "self_check_conclusion", "supervision_conclusion"):
            if str(cj.get(key) or "").strip():
                filled.add(key)

        parts: list[str] = []
        if rtype in ("巡视", "旁站") and str(rec.problems or "").strip():
            parts.append(f"问题及处理情况：{rec.problems}")
        if rtype == "验收":
            if str(cj.get("acceptance_type") or "").strip():
                parts.append(f"验收类型：{cj['acceptance_type']}")
            if str(cj.get("acceptance_content") or "").strip():
                parts.append("验收内容：已按要点逐项写入")
            if str(cj.get("self_check_conclusion") or "").strip():
                parts.append(f"施工单位自检结论：{cj['self_check_conclusion']}")
            if str(cj.get("supervision_conclusion") or "").strip():
                parts.append(f"监理验收结论：{cj['supervision_conclusion']}")
        if parts:
            written_lines.append(f"· #{rec.id} " + "；".join(parts))
    if written_lines:
        lines.append("已写入：")
        lines.extend(written_lines)
    ids_by_type: dict[str, list[int]] = {}
    for rtype, rec, _photos in created:
        ids_by_type.setdefault(rtype, []).append(int(rec.id))


    _points_pending = any(
        rtype == "验收"
        and (rec.content_json or {}).get("acceptance_points")
        and not str((rec.content_json or {}).get("acceptance_content") or "").strip()
        for rtype, rec, _ in created
    )
    try:
        type_confirmation = split_record_confirm.build_type_confirmation(
            groups, display=_split_record_display_name,
            created_ids=ids_by_type, stage="created",
            filled_by_type=filled_by_type,
            closing=(
                "以上按类型带出，请确认是否符合现场情况；不符合直接说要改哪项，"
                "要补的栏位一并告诉我。都符合就回「写入正式记录」。"
                if _points_pending
                else "以上内容已写入记录；要改哪项直接说。"
            ),
        )
    except Exception:
        logger.debug("split type confirmation failed", exc_info=True)
        type_confirmation = ""
    if type_confirmation:
        lines.append("")
        lines.append(type_confirmation)



    missing_all: list[dict] = []
    try:
        from app.services.doc_quality import missing_fields as _missing_fields

        seen_keys: set[str] = set()
        for rtype, rec, _photos in created:
            values = {
                "work_content": rec.work_content,
                "content": rec.work_content,
                "section": rec.section,
                "location": rec.location,
                "problems": rec.problems,
                "treatment": rec.treatment,
                "start_time": rec.inspection_start_time or rec.station_start_time,


                "inspection_photos": rec.inspection_photos or [],
                **(rec.content_json or {}),
            }
            for item in _missing_fields(rtype, values):
                key = str(item.get("key") or item.get("label") or "")
                if key and key not in seen_keys:
                    seen_keys.add(key)
                    missing_all.append(item)
    except Exception:
        logger.debug("split missing fields failed", exc_info=True)
        missing_all = []
    return _ok(
        "\n".join(lines),
        cards=cards,
        actions=[],
        undo=None,
        data={"record_ids": [rec.id for _, rec, _ in created], "split": True,
              "type_confirmation": type_confirmation,
              "missing_fields": missing_all},
    )


def _split_content(g, rtype: str, project_name: str = "", orgs=()) -> str:





    hints = multi_image_split.clean_hints(g.hints, project_name=project_name, orgs=orgs)
    if hints:

        joined = multi_image_split.scrub_reading_noise("；".join(hints))
        return joined[:2000]
    if rtype == "待定":
        return "待确认归类（由现场照片自动分组，待补充类型与内容）"
    return f"{rtype}（由{len(g.images)}张现场照片自动归类，待补全内容）"


async def _create_work_record(ctx: ToolContext, args: dict) -> dict:
    content = str(args.get("work_content") or args.get("content") or args.get("description") or "").strip()


    _content_raw = content
    _wm_tail: dict = {}
    if content and multi_image_split.looks_like_watermark_tail(content):
        _cleaned, _wm_tail = multi_image_split.split_hint(content)
        if _cleaned:
            content = _cleaned
        for _k, _v in _wm_tail.items():
            if not str(args.get(_k) or "").strip():
                args[_k] = _v


    if content:
        content = multi_image_split.scrub_watermark_noise(content)
        content = multi_image_split.scrub_reading_noise(content)


    if content and _content_is_placeholder(content, _norm_record_type(str(args.get("record_type") or ""))):
        content = ""
        args["work_content"] = ""
        args["content"] = ""
    section = str(args.get("section") or "").strip()





    if not section:
        section = str(args.get("station_part") or args.get("station_location")
                      or args.get("acceptance_section") or args.get("work_area") or "").strip()
        if section:
            args["section"] = section



    _process_text = str(args.get("station_process") or "").strip()
    if section and _process_text and _process_text in section:
        _rest = section.replace(_process_text, "").strip(" ，,、;；")
        if _rest:
            section = _rest
            args["section"] = section
    location = str(args.get("location") or "").strip()

    if not content:
        content = str(args.get("station_process") or args.get("construction_process")
                      or args.get("work_process") or "").strip()
        if content:
            args["work_content"] = content
            args["content"] = content



    orig_args = args



    if "_write_through" in args:
        write_through = bool(args.get("_write_through"))
    else:
        write_through = wants_write_through_ctx(ctx)



    _split_result = await _maybe_handle_multi_image_split(ctx, args, orig_args)
    if _split_result is not None:
        return _split_result


    raw_type = _norm_record_type(str(args.get("record_type") or "")) or ""
    _weida = _is_weida(raw_type, args, ctx.message or "")
    _form = record_field_spec.form_for_record_type(raw_type, _weida) or ""
    if _form:
        args = apply_canonical_form_fields(args, _form)
        args = normalize_extra_fields(args, _form)






    _pending_images = (
        [str(u).strip() for u in (ctx.images or []) if str(u).strip()]
        or [str(u).strip() for u in (args.get("_agent_images") or []) if str(u).strip()]
    )
    if _pending_images:
        _photo_field = next(
            (f for f in record_field_spec.fields_of(_form)
             if str(f.get("canonical") or "") == "photo"
             or str(f.get("key") or "").find("photo") >= 0
             or str(f.get("kind") or "") == "image"),
            None,
        )
        if _photo_field and not _field_value(args, _photo_field):

            args = _set_field_persist(orig_args, args, _photo_field, str(_pending_images[0]))
        if not args.get("_agent_images"):
            args["_agent_images"] = list(_pending_images)
            orig_args["_agent_images"] = list(_pending_images)



    if section and content:
        pname = str(getattr(ctx.project, "name", "") or "").strip() if ctx.project is not None else ""
        looks_like_project = bool(pname and (section == pname or pname in section or section in pname))
        looks_like_project = looks_like_project or section.endswith(("项目", "项目部"))
        if looks_like_project:
            args["section"] = section = content







    if (not content and not section and not location) and (
        raw_type not in ("验收", "待定") or not _pending_images
    ):
        return _need_more(["记录内容或施工区域"], "请说明记录内容与位置，例如「3号楼二层，钢筋绑扎，天气晴」。")





    raw_type = str(args.get("record_type") or "").strip()
    record_type = _norm_record_type(raw_type)
    if record_type is None:

        has_entity = bool(content or section or location or _pending_images)
        if raw_type and ("待定" in raw_type or "不确定" in raw_type):
            record_type = "待定"
        elif has_entity and (
            args.get("_auto_tbd")
            or agent_request_plan.wants_zero_required_stash(
                ctx.message or "", bool(_pending_images), raw_type or None)
        ):



            record_type = "待定"
        elif has_entity:


            return _need_more(
                ["记录类型"],
                "照片和现场信息我先记着。这条要整理成巡视、旁站、验收还是见证记录？直接说一声就行。",
            )
        else:
            return _need_more(
                ["记录类型"],
                "这条要记成哪一类？直接回复记录类型就行。",
            )
    record_date = _parse_date(args.get("record_date")) or datetime.now().date()




    if (
        record_type in ("巡视", "旁站", "验收", "见证")
        and not str(section or "").strip()
        and not str(location or "").strip()
        and not _pending_images
    ):
        return _need_more(
            ["施工部位"],
            f"这条{record_type}记在哪个部位？例如「三层梁板」「K10-360段」，说完我就补上。",
        )

    if record_type == "平行检验":
        from app.services.agent_form_requirements import resolve_event_form

        fields = {key: value for key, value in args.items() if value not in (None, "")}
        resolved = resolve_event_form({"evidence": []}, {
            "record_type": "平行检验",
            "record_type_confirmed": True,
            "date": record_date.isoformat(),
            "section": section,
            "location": location,
            "content": content,
            "forms": ["gd_b_213_pingxing"],
            "entity_fields": project_fields(ctx.project),
            "fields": {"gd_b_213_pingxing": fields},
        })
        if resolved["missing_fields"] or resolved["invalid_fields"] or resolved["conflicts"]:
            conflict = next(iter(resolved["conflicts"]), None)
            if conflict:
                candidates = list(dict.fromkeys(
                    str(item.get("value") or "").strip()
                    for item in conflict.get("candidates", []) if str(item.get("value") or "").strip()
                ))
                return _need_more(
                    [conflict["label"]],
                    f"{conflict['label']}我这边读到几个不同的说法"
                    f"（{'、'.join(candidates) if candidates else '以你说的为准'}），你说一下按哪个算就行。",
                )
            field = next((item for item in resolved["fields"] if item.get("missing") or item.get("validation_error")), None)
            if field:




                return _need_more(
                    [field["label"]],
                    field.get("validation_error")
                    or agent_reply_variants.missing_field_ask(
                        str(field["label"]), _draft_context_version(args)),
                )
        if args.get("_require_confirmation") and not args.get("_execution_confirmed"):
            return _need_more(
                ["最终确认"],
                "平行检验字段已按当前表式合同补齐。请核对后回复“确认生成”；现在尚未写入正式记录。",
                options={"最终确认": ["确认生成", "继续修改"]},
            )
        values = resolved["values"]
        permission = "inspection"
        if not ctx.user.has_permission(permission):
            return _ok(f"当前角色无权创建{permission}类记录", ok=False)
        detail_parts = [
            str(values.get("record") or "").strip(),
            f"使用仪器设备名称及编号：{values['instrument']}" if values.get("instrument") else "",
            f"实测数据明细：{values['measure_data']}" if values.get("measure_data") else "",
        ]
        parallel = ParallelInspection(
            user_id=ctx.user.id,
            project_id=ctx.project_id,
            inspect_date=record_date.isoformat(),
            part=str(values.get("section") or section).strip(),
            item=str(values.get("acceptance_content") or "").strip(),
            method=str(values.get("method") or "").strip(),
            basis=str(values.get("basis") or "").strip(),
            result_detail="\n".join(part for part in detail_parts if part),
            conclusion=str(values.get("conclusion") or "").strip(),
            treatment=str(values.get("handling") or "").strip(),
        )
        ctx.db.add(parallel)
        await ctx.db.flush()
        await _audit(ctx.db, ctx.user, "agent_write", {
            "tool": "create_work_record", "entity": "parallel_inspection", "id": parallel.id,
        })
        await ctx.db.commit()
        return _ok(
            f"已创建平行检验记录 #{parallel.id}｜{parallel.part}｜{parallel.item}",
            card={"kind": "parallel_inspection", "id": parallel.id, "title": "平行检验记录", "sub": parallel.part, "time": parallel.inspect_date},
            cards=[{"kind": "parallel_inspection", "id": parallel.id, "title": "平行检验记录", "sub": parallel.part, "time": parallel.inspect_date}],
            actions=[{"type": "navigate", "label": "查看平行检验", "url": "/pages/parallel/index"}],
            undo={"tool": "create_work_record", "entity": "parallel_inspection", "id": parallel.id},
            data={"parallel_inspection_id": parallel.id, "record_type": "平行检验"},
        )



    hazard_type = str(args.get("hazard_type") or args.get("hazard_name") or "").strip()
    is_weida = _is_weida(record_type, args, ctx.message)



    if record_type == "巡视" and not str(args.get("problems") or "").strip():
        hit = _backfill_no_issue(ctx.message)
        if hit:
            args["problems"] = hit

    if record_type == "旁站" and not str(args.get("station_conclusion") or "").strip():
        hit = _backfill_no_issue(ctx.message)
        if hit:
            args["station_conclusion"] = hit

    if record_type == "旁站" and not str(args.get("station_content") or "").strip() and content:
        args["station_content"] = content


    extracted: dict[str, str] = {}
    if record_type == "旁站":
        from app.services import pangzhan_templates, pangzhan_extract
        process = str(args.get("station_process") or args.get("station_part") or "").strip()
        prefill = pangzhan_templates.build_prefill(process)
        _prefill_source = prefill.get("source", "")


        _src_text = " ".join(str(x or "") for x in (
            ctx.message, content, args.get("station_content"),
            args.get("work_content"), args.get("material_info"),
        ))
        extracted = pangzhan_extract.extract_pangzhan_fields(_src_text)
        for key, val in extracted.items():
            if val and not str(args.get(key) or "").strip():
                args[key] = val


        existing_content = str(args.get("station_content") or "").strip()
        if not existing_content and content:
            existing_content = content
        if extracted:



            pass


        _supervision = prefill["station_supervision_status"]
        for key, val in extracted.items():
            _alias = {
                "worker_count": "作业人数", "material_info": "材料", "qa_onsite": "质检员",
                "self_check": "自查", "slump": "坍落度", "test_blocks": "试块",
                "mechanical": "机械", "safety_onsite": "安全员",
            }.get(key, key)
            _supervision = re.sub(
                rf"([^\n]*{re.escape(_alias)}[^\n]*?)：待核",
                lambda m: m.group(1) + f"：{val}（已提取）",
                _supervision,
            )
        if not str(args.get("station_supervision_status") or "").strip():
            args["station_supervision_status"] = _supervision



        _conclusion = str(args.get("station_conclusion") or "").strip()
        if _conclusion:
            _problems = str(args.get("problems") or "").strip()
            if not _problems:
                args["problems"] = _conclusion






        if existing_content:
            args["station_content"] = existing_content
        elif prefill["station_content"]:


            plain = re.sub(r"【[^】]*】", "", prefill["station_content"]).strip("。；; ")
            args["station_content"] = plain



    matched_entry = None
    if record_type == "验收":
        acc_field = _acceptance_content_field()
        acc_value = _field_value(args, acc_field) if acc_field else ""
        ask_state = args.get("_acceptance_ask_state")




        if ask_state and isinstance(ask_state, dict):
            reply_text = (ctx.message or "").strip()



            if (any(h in reply_text for h in ("？", "?"))
                    or turn_kind(ctx) == "control"):


                orig_args.pop("_acceptance_ask_state", None)
                args.pop("_acceptance_ask_state", None)
            else:
                entry = _aat_find_entry(str(ask_state.get("div") or ""),
                                        str(ask_state.get("item") or ""))
                if entry and entry.get("验收要点_询问式"):
                    aggregated = None
                    if _looks_like_reply(reply_text):
                        try:
                            aggregated = await _aat_aggregate_reply(
                                entry["验收要点_询问式"], reply_text)
                        except Exception:
                            aggregated = None
                    if aggregated:
                        built = _build_acceptance_content(entry, aggregated)
                        args = _set_field_persist(orig_args, args, acc_field, built)
                        concl_field = next(
                            (f for f in record_field_spec.ask_fields("acceptance_record")
                             if f.get("canonical") == "supervision_conclusion"), None)
                        if concl_field:


                            args = _set_field_persist(
                                orig_args, args, concl_field,
                                _aat_generate_conclusion(aggregated))

                        _ask_fields = record_field_spec.ask_fields("acceptance_record")
                        sc_field = next(
                            (f for f in _ask_fields
                             if f.get("canonical") == "self_check_conclusion"), None)
                        if sc_field:
                            args = _set_field_persist(
                                orig_args, args, sc_field,
                                _aat_generate_self_check_conclusion(aggregated))
                        orig_args.pop("_acceptance_ask_state", None)
                        args.pop("_acceptance_ask_state", None)
                    else:


                        if not _aat_already_asked(args, ask_state):
                            matched_entry = entry






        if not (ask_state and isinstance(ask_state, dict)):
            acc_query = _acceptance_query(section, content,
                                          str(args.get("location") or ""), ctx.message or "")
            prefer = _acceptance_prefer_kind(ctx)
            strong = acceptance_checklists.strong_match(acc_query, prefer_kind=prefer) if acc_query else None
            if strong:
                entry = _aat_find_entry(str(strong.get("div") or ""),
                                        str(strong.get("item") or ""))
                if entry and entry.get("验收要点_询问式"):
                    if _aat_already_asked(args, strong):


                        pass
                    else:


                        _st = {"div": str(strong.get("div") or ""),
                               "item": str(strong.get("item") or "")}
                        args["_acceptance_ask_state"] = _st
                        orig_args["_acceptance_ask_state"] = _st
                        args["_acceptance_asked"] = _st
                        orig_args["_acceptance_asked"] = _st
                        matched_entry = entry
                else:
                    args = _set_field_value(args, acc_field, str(strong["points"]))
            else:
                direct = acceptance_checklists.strong_match(ctx.message or "", prefer_kind=prefer)
                if direct:
                    entry = _aat_find_entry(str(direct.get("div") or ""),
                                            str(direct.get("item") or ""))
                    if entry and entry.get("验收要点_询问式"):
                        if _aat_already_asked(args, direct):

                            pass
                        else:
                            _st = {"div": str(direct.get("div") or ""),
                                   "item": str(direct.get("item") or "")}
                            args["_acceptance_ask_state"] = _st
                            orig_args["_acceptance_ask_state"] = _st
                            args["_acceptance_asked"] = _st
                            orig_args["_acceptance_asked"] = _st
                            matched_entry = entry
                    else:
                        args = _set_field_value(args, acc_field, str(direct["points"]))


        acc_type_field = _acceptance_type_field()
        if acc_type_field and not _field_value(args, acc_type_field):


            acc_src = " ".join(x for x in (
                str(ctx.message or ""), content, section,
                str(args.get("location") or ""), str(ctx.material or "")
            ) if str(x or "").strip())
            inferred = _infer_acceptance_type(acc_src)
            if not inferred and matched_entry:
                inferred = _acceptance_type_from_entry(matched_entry)
            if inferred:
                args = _set_field_persist(orig_args, args, acc_type_field, inferred)




        acc_concl_field = next(
            (f for f in record_field_spec.ask_fields("acceptance_record")
             if f.get("canonical") == "supervision_conclusion"), None)
        if acc_concl_field and not matched_entry and not _field_value(args, acc_concl_field):
            concl = str(args.get("acceptance_result") or "").strip()
            if not concl:
                concl = next(
                    (h for h in _NO_ISSUE_HINTS if h in (ctx.message or "")), "") or ""
            if concl:
                args = _set_field_persist(orig_args, args, acc_concl_field, concl)






    assist = assist_fields(record_type, is_weida)
    missing = [
        f for f in assist
        if not (_time_filled(args, f)
                if f.get("canonical") in ("start_time", "end_time")
                else _field_value(args, f))
    ]
    required_missing = [f for f in missing if bool(f.get("required"))]

    if missing and (required_missing or not stop_optional_ctx(ctx)):
        labels = [str(f.get("label") or f.get("canonical") or "") for f in missing]
        current = labels[0] if labels else "信息"



        _ask_turn = _draft_context_version(args, orig_args)
        if record_type == "验收" and not matched_entry:


            reply = agent_reply_variants.acceptance_procedure_ask(_ask_turn)
        else:

            reply = agent_reply_variants.missing_field_ask(
                current, _ask_turn, required=bool(missing[0].get("required")))
        result = _need_more(labels, reply)
        if matched_entry:


            from app.services import acceptance_ask_together as _aat
            block = _aat.assemble_ask_block(matched_entry)
            result["reply"] = block + "\n\n" + (
                f"另外「{current}」你要是顺手有，也一起说给我就行。")
            result["ask_block"] = block
            result["ask_mode"] = "together"

        return result





    if record_type == "验收" and matched_entry and not write_through:
        if stop_optional_ctx(ctx):
            orig_args.pop("_acceptance_ask_state", None)
            args.pop("_acceptance_ask_state", None)
        else:
            from app.services import acceptance_ask_together as _aat
            block = _aat.assemble_ask_block(matched_entry)
            result = _need_more(
                [str((acc_field or {}).get("label") or "验收内容（验收要点）")],
                block + "\n\n你照实际情况说一句就行，我来整理成验收内容和结论。",
            )
            result["ask_block"] = block
            result["ask_mode"] = "together"
            return result





    if record_type == "验收":
        _acc_check = _acceptance_content_field()
        if _acc_check and _is_inquiry_style_content(_field_value(args, _acc_check)):
            asked = args.get("_acceptance_asked")
            entry = (_aat_find_entry(str(asked.get("div") or ""), str(asked.get("item") or ""))
                     if isinstance(asked, dict) else None)
            items = (entry.get("验收要点_询问式") or []) if entry else []
            aggregated = _rule_aggregate_acceptance(items, ctx.message or "")
            if entry and aggregated:
                rebuilt = _build_acceptance_content(entry, aggregated)
                args = _set_field_persist(orig_args, args, _acc_check, rebuilt)
                concl_field = next(
                    (f for f in record_field_spec.ask_fields("acceptance_record")
                     if f.get("canonical") == "supervision_conclusion"), None)
                if concl_field:
                    args = _set_field_persist(
                        orig_args, args, concl_field, _aat_generate_conclusion(aggregated))

                _af = record_field_spec.ask_fields("acceptance_record")
                sc_field2 = next(
                    (f for f in _af if f.get("canonical") == "self_check_conclusion"), None)
                if sc_field2:
                    args = _set_field_persist(
                        orig_args, args, sc_field2,
                        _aat_generate_self_check_conclusion(aggregated))
            elif write_through:

                args = _set_field_persist(orig_args, args, _acc_check, "")
            else:
                return _need_more(
                    ["验收内容（验收要点）"],
                    "验收内容现在还是逐项询问句，不能当正式记录用。请照实际情况说一句结论"
                    "（例如「4 项都符合」或「第 2 项不符合，原因是…」），我来逐条整理成验收内容和结论。",
                )



    from app.services.agent_form_requirements import resolve_event_form
    project_values = project_fields(ctx.project)
    resolved_form = resolve_event_form({"evidence": [], "system_project": project_values}, {
        "record_type": record_type,
        "record_type_confirmed": True,
        "date": record_date.isoformat(),
        "section": section,
        "location": location,
        "content": content,
        "forms": [_form] if _form else [],
        "entity_fields": project_values,
        "fields": {_form: args} if _form else args,
    }) if _form else None
    contract_snapshot: dict[str, Any] = {}
    if resolved_form:





        if write_through:
            for _k in ("missing_fields", "missing_labels", "invalid_fields", "conflicts"):
                resolved_form[_k] = []
        blocked = (
            (not write_through and bool(resolved_form.get("missing_fields")))
            or resolved_form.get("conflicts")
            or resolved_form.get("invalid_fields")
            or resolved_form.get("materialization_error")
        )
        if blocked:
            conflict = next(iter(resolved_form.get("conflicts") or []), None)
            if conflict:
                candidates = list(dict.fromkeys(
                    str(item.get("value") or "").strip()
                    for item in conflict.get("candidates", []) if str(item.get("value") or "").strip()
                ))
                return _need_more(
                    [conflict.get("label") or conflict.get("canonical")],
                    f"{conflict.get('label') or conflict.get('canonical')}我这边读到几个不同的说法"
                    f"（{'、'.join(candidates) if candidates else '以你说的为准'}），你说一下按哪个算就行。",
                )
            invalid = next(iter(resolved_form.get("invalid_fields") or []), None)
            field = next((item for item in resolved_form.get("fields") or [] if item.get("missing") or item.get("validation_error")), None)
            if invalid or field:
                item = invalid or field or {}
                label = item.get("label") or item.get("canonical") or "必填项"


                return _need_more(
                    [label],
                    item.get("message") or item.get("validation_error")
                    or agent_reply_variants.missing_field_ask(
                        str(label), _draft_context_version(args)),
                )
            return _need_more(["表式字段"], str(resolved_form.get("materialization_error") or "请补全该表式字段"))

        for key, value in (resolved_form.get("values") or {}).items():
            if value not in (None, ""):
                args[key] = value
        contract_snapshot = {
            "form_code": _form,
            "form_contract_version": resolved_form.get("contract_version") or "",
            "confirmed_fields": {
                **(dict(resolved_form.get("values") or {})),



                **({k: v for k, v in extracted.items()
                    if v and k in ("worker_count", "material_info", "qa_onsite",
                                   "self_check", "slump", "test_blocks", "mechanical",
                                   "safety_onsite")} if record_type == "旁站" else {}),
            },
            "field_sources": dict(resolved_form.get("sources") or {}),
            "form_requirements": resolved_form,
        }





    if (args.get("_require_confirmation") and not args.get("_execution_confirmed")
            and not write_through):
        return _need_more(
            ["最终确认"],
            agent_reply_variants.final_confirm_ask(_draft_context_version(args, orig_args)),
            options={"最终确认": ["确认生成", "继续修改"]},
        )

    worker_count = args.get("worker_count")
    try:
        worker_count = int(worker_count) if worker_count not in (None, "") else None
    except (TypeError, ValueError):

        digits = re.findall(r"\d+", str(worker_count or ""))
        worker_count = int(digits[0]) if digits else None


    inspection_start = inspection_end = None
    if record_type == "巡视":
        inspection_start, inspection_end = _parse_time_range(args.get("inspection_time"), record_date)
        start_single = _parse_time(args.get("inspection_start_time"), record_date)
        end_single = _parse_time(args.get("inspection_end_time"), record_date)
        inspection_start = start_single or inspection_start
        inspection_end = end_single or inspection_end


    if record_type == "验收":
        acc_field = _acceptance_content_field()
        if acc_field and not _field_value(args, acc_field):
            cands = _acceptance_cands_from_args(args)
            probe = _field_value(args, acc_field)
            if not probe:
                probe = ctx.message or ""
            resolved = _acceptance_resolve(probe, cands or None)
            if resolved:
                args = _set_field_value(args, acc_field, str(resolved["points"]))


    args.pop(_ACCEPT_CANDS_KEY, None)
    args.pop(_ACCEPT_CANDS_ORDER, None)
    args.pop("_acceptance_ask_state", None)

    args.pop("_write_through", None)
    _agent_images = [str(u).strip() for u in (args.pop("_agent_images", None) or []) if str(u).strip()]
    inspection_photos = None
    witness_photos = None
    if _agent_images:


        if record_type == "见证":
            witness_photos = list(_agent_images)
        else:
            inspection_photos = list(_agent_images)

    record = WorkRecord(
        record_type=record_type,
        status=WorkRecordStatus.DRAFT.value,
        creator_id=ctx.user.id,
        project_id=ctx.project_id,
        section=section or None,
        location=location or None,
        work_content=content or None,
        weather=str(args.get("weather") or "")[:16] or None,
        problems=str(args.get("problems") or ""),
        treatment=str(args.get("treatment") or ""),
        worker_count=worker_count,
        record_date=record_date,

        inspection_start_time=inspection_start,
        inspection_end_time=inspection_end,

        station_process=str(args.get("station_process") or "")[:256] or None,
        station_location=str(args.get("station_part") or args.get("station_location") or "")[:256] or None,
        station_content=str(args.get("station_content") or "")[:2000] or None,
        station_supervision_status=str(args.get("station_supervision_status") or "")[:2000] or None,
        station_conclusion=str(args.get("station_conclusion") or "")[:256] or None,
        station_start_time=_parse_time(args.get("station_start_time"), record_date),
        station_end_time=_parse_time(args.get("station_end_time"), record_date),
        acceptance_result=str(args.get("acceptance_result") or "")[:32] or None,

        inspection_photos=inspection_photos,
        witness_photos=witness_photos,
        acceptance_participants=str(args.get("acceptance_participants") or "").strip() or None,
        acceptance_basis=str(args.get("acceptance_basis") or ""),
        witness_material_name=str(args.get("witness_material_name") or "")[:128] or None,
        witness_material_spec=str(args.get("witness_material_spec") or "")[:256] or None,
        witness_quantity=str(args.get("witness_quantity") or "")[:32],
        witness_unit=str(args.get("witness_unit") or "")[:16],
        witness_cert_no=str(args.get("witness_cert_no") or "")[:64],
        content_json={
            "source": "agent",

            "voice_text": _content_raw,
            **({"watermark_tail": _wm_tail} if _wm_tail else {}),
            **contract_snapshot,
            **({"prov_fields": extra_values(args)} if extra_values(args) else {}),
            **({"hazard_type": hazard_type} if (is_weida and hazard_type) else {}),
            **({"wind": str(args.get("wind"))[:16]} if args.get("wind") else {}),
            **({"subcontract_unit": str(args.get("subcontract_unit"))[:128]}
               if args.get("subcontract_unit") else {}),

            **({"inspector": _inspector_name(
                [_wm_tail.get("person")], str(getattr(ctx.user, "real_name", "") or ""))}
               if record_type in ("巡视", "旁站") else {}),

            **({"qa_onsite": "是", "self_check": "是"} if record_type == "旁站" else {}),
        },
    )
    ctx.db.add(record)
    await ctx.db.flush()
    await _audit(ctx.db, ctx.user, "agent_write", {
        "tool": "create_work_record", "entity": "work_record", "id": record.id,
    })
    await ctx.db.commit()

    where = "、".join([v for v in (section, location) if v]) or "未填写区域"
    if len(where) > 26:
        where = where[:26] + "…"
    reply = f"已记录：{record_type}｜{where}"
    if content:
        brief = re.sub(r"\s+", " ", str(content)).strip()

        if len(brief) > 40:
            brief = brief[:40] + "…"
        reply += f"\n内容：{brief}"



    reply += "\n" + agent_reply_variants.created_tail(int(record.id or 0))
    if record_type == "待定":




        reply += "\n" + agent_reply_variants.tbd_tail(int(record.id or 0))
    if is_weida:
        reply += ("\n这是危大工程巡视：生成文书时选《危险性较大的分部分项工程监理巡视检查记录表》"
                  f"（GDAQ30306），检查项会按「{hazard_type or '危大类型'}」自动带出。")


    if _agent_images:
        reply += f"\n本轮 {len(_agent_images)} 张现场照片已挂到这条记录，无需重复上传。"
    else:
        reply += "\n现场照片可点下方「+」选择相册或拍摄（可选，自动加水印挂到这条记录）。"
    return _ok(
        reply,
        card={
            "kind": "work_record",
            "id": record.id,
            "title": f"{record_type}记录",
            "sub": f"{where}",
            "status": record.status,
            "time": str(record_date),
            "extra": content[:80],
        },
        cards=[{
            "kind": "work_record", "id": record.id, "title": f"{record_type}记录",
            "sub": where, "status": record.status, "time": str(record_date),
        }],
        actions=[],
        undo={"tool": "create_work_record", "entity": "work_record", "id": record.id},

        data={"record_id": record.id, "photo_count": len(_agent_images)},
    )


async def _create_hazard(ctx: ToolContext, args: dict) -> dict:
    desc = str(args.get("description") or args.get("content") or args.get("risk") or ctx.message or "").strip()
    if not desc:
        return _need_more(["隐患描述"], "请描述现场情况，例如「楼面积水还有碎石，有滑倒风险」。")

    payload = await _llm_json(
        "请把下面这段监理现场描述整理成隐患识别结果 JSON，字段：\n"
        '{"has_hazard": 布尔, "risk_status": "存在隐患"或"未发现隐患", '
        '"risk_category": "类别（如临边防护/临时用电/高处作业/文明施工等，8 字内）", '
        '"top1_risk": "最主要风险（20 字内）", "evidence": ["现场证据，2~4 条"], '
        '"recheck_suggestion": ["复查建议，2~4 条"]}\n'
        "只输出 JSON。\n\n描述：" + desc,
        "你是建筑工程安全隐患识别专家。",
    ) or {}
    risk_status = str(payload.get("risk_status") or "").strip()
    has_hazard = payload.get("has_hazard")
    if has_hazard is None:
        has_hazard = risk_status != "未发现隐患"
    if not risk_status:
        risk_status = "存在隐患" if has_hazard else "未发现隐患"
    evidence = payload.get("evidence") if isinstance(payload.get("evidence"), list) else []
    recheck = payload.get("recheck_suggestion") if isinstance(payload.get("recheck_suggestion"), list) else []
    top1 = str(payload.get("top1_risk") or desc)[:200]

    if not has_hazard:
        return _ok(
            f"按描述判断未发现明显隐患：{desc[:60]}。如确有隐患，请补充区域与具体现象。",
            data={"has_hazard": False},
        )

    hazard = Hazard(
        project_id=ctx.project_id,
        reporter_id=ctx.user.id,
        status=HazardStatus.REPORTED.value,
        risk_status=risk_status,
        risk_category=str(payload.get("risk_category") or "")[:32] or None,
        top1_risk=top1,
        evidence=[str(x)[:200] for x in evidence][:6],
        recheck_suggestion=[str(x)[:200] for x in recheck][:6],
        section=str(args.get("section") or "").strip() or None,
        location=str(args.get("location") or "").strip() or None,
        image_path=str(args.get("image_path") or "").strip() or None,
        remark=f"[聊天录入] {desc[:400]}",
    )
    ctx.db.add(hazard)
    await ctx.db.flush()
    await _audit(ctx.db, ctx.user, "agent_write", {
        "tool": "create_hazard", "entity": "hazard", "id": hazard.id,
    })
    await ctx.db.commit()

    lines = [f"已创建隐患记录 #{hazard.id}｜{hazard.risk_status}"]
    if hazard.risk_category:
        lines.append(f"类别：{hazard.risk_category}")
    lines.append(f"主要风险：{top1}")
    if evidence:
        lines.append("证据：" + "；".join(str(x) for x in evidence[:3]))
    if recheck:
        lines.append("复查建议：" + "；".join(str(x) for x in recheck[:3]))
    if hazard.image_path:
        lines.append("取证影像：已挂 1 张现场照片。")
    else:
        lines.append("提示：文字录入不含取证影像。要补取证照片，请到「隐患识别」页拍一张（自动识别并挂到本条）；也可稍后在隐患详情里补录。")
    return _ok(
        "\n".join(lines),
        card={
            "kind": "hazard", "id": hazard.id, "title": top1,
            "sub": f"{hazard.section or ''} {hazard.location or ''}".strip() or "未填写位置",
            "status": hazard.risk_status, "time": str(datetime.now().date()),
        },
        cards=[{
            "kind": "hazard", "id": hazard.id, "title": top1,
            "sub": (hazard.section or hazard.location or "未填写位置"),
            "status": hazard.risk_status, "time": str(datetime.now().date()),
        }],
        actions=[{"type": "navigate", "label": "查看隐患", "url": "/pages/hazards/index"}],
        undo={"tool": "create_hazard", "entity": "hazard", "id": hazard.id},
        data={"hazard_id": hazard.id},
    )


async def _create_hazard_rectification_doc(ctx: ToolContext, args: dict) -> dict:

    try:
        hazard_id = int(args.get("hazard_id"))
    except (TypeError, ValueError):
        return _need_more(["隐患编号"], "请提供要生成整改通知的隐患编号；先查询隐患列表也可以。")
    if hazard_id <= 0:
        return _need_more(["隐患编号"], "隐患编号必须是正整数，请重新提供。")

    from app.routers.hazard import create_rectification_doc

    result = await create_rectification_doc(
        hazard_id,
        deadline=str(args.get("deadline") or "").strip() or None,
        user=ctx.user,
        db=ctx.db,
    )
    doc_id = int(result["doc_id"])
    hazard = await ctx.db.get(Hazard, hazard_id)
    title = f"安全隐患整改通知单_{hazard.top1_risk if hazard else hazard_id}"
    return _ok(
        f"已从隐患 #{hazard_id} 生成并关联 GDAQ30308 整改通知单 #{doc_id}。文书保持草稿状态，签发/签收信息需按实际业务完成。",
        card={"kind": "document", "id": doc_id, "title": title,
              "sub": "GDAQ30308 安全隐患整改通知", "status": result.get("doc_status", "草稿")},
        cards=[{"kind": "document", "id": doc_id, "title": title,
                "sub": "GDAQ30308 安全隐患整改通知", "status": result.get("doc_status", "草稿")}],
        actions=[{"type": "navigate", "label": "查看整改通知", "url": "/pages/documents/index"},
                 {"type": "navigate", "label": "查看隐患闭环", "url": f"/pages/hazards/index?id={hazard_id}"}],
        data={"doc_id": doc_id, "hazard_id": hazard_id,
              "form_code": "gdaq_30308_yinhuan", "hazard_status": result.get("hazard_status")},
    )


async def _create_hazard_reply_doc(ctx: ToolContext, args: dict) -> dict:

    try:
        hazard_id = int(args.get("hazard_id"))
    except (TypeError, ValueError):
        return _need_more(["隐患编号"], "请提供要生成整改回复单的隐患编号。")
    from app.routers.hazard import create_reply_doc
    result = await create_reply_doc(
        hazard_id,
        req=__import__("app.routers.hazard", fromlist=["HazardReplyDocRequest"]).HazardReplyDocRequest(
            rectify_desc=str(args.get("rectify_desc") or "").strip() or None,
            rechecker=str(args.get("rechecker") or "").strip() or None,
        ),
        user=ctx.user,
        db=ctx.db,
    )
    return _ok(
        f"已生成并关联隐患 #{hazard_id} 的 GDAQ20309 整改回复单 #{result['doc_id']}；复查尚未发生时不会填入复查人。",
        card={"kind": "document", "id": result["doc_id"], "title": "安全隐患整改回复单", "status": result.get("doc_status", "草稿")},
        data={"doc_id": result["doc_id"], "hazard_id": hazard_id, "form_code": "gdaq_30309_huifu", "hazard_status": result.get("hazard_status")},
    )


async def _recheck_hazard(ctx: ToolContext, args: dict) -> dict:
    try:
        hazard_id = int(args.get("hazard_id"))
    except (TypeError, ValueError):
        return _need_more(["隐患编号"], "请提供要复查的隐患编号。")
    from app.routers.hazard import recheck_hazard, RecheckRequest
    result = await recheck_hazard(
        hazard_id, RecheckRequest(passed=bool(args.get("passed")), remark=str(args.get("remark") or "").strip() or None),
        user=ctx.user, db=ctx.db,
    )
    return _ok(
        f"隐患 #{hazard_id} 已完成复查：{('合格，已闭环' if result.get('passed') else '不合格，已驳回整改')}。",
        data=result,
    )


async def _dispatch_task(ctx: ToolContext, args: dict) -> dict:

    title = str(args.get("title") or "").strip()
    if not title:
        return _need_more(["任务标题"], "请说一下任务标题，例如「检查 3 号楼二层临边防护」。")

    from app.models.task_assignment import TaskAssignment, TaskCategory, TaskPriority
    from app.routers.task import CreateTaskRequest
    assignee_id: int | None = None
    assignee_name = str(args.get("assignee_name") or args.get("assignee") or "").strip()
    raw_id = str(args.get("assignee_id") or "").strip()
    if raw_id.isdigit():
        assignee_id = int(raw_id)
    elif assignee_name:
        from app.services.permissions import project_members_with_permission
        rows = await project_members_with_permission(ctx.db, ctx.project_id, "task_receive")
        for member, user_row in rows:
            names = {user_row.real_name or "", user_row.username or ""}
            if assignee_name in names or assignee_name in (user_row.real_name or ""):
                assignee_id = user_row.id
                break
        if assignee_id is None:
            candidates = "、".join(
                f"{u.real_name}" for _m, u in rows[:8]
            ) or "（本项目暂无可派人成员）"
            return _need_more(
                ["被指派人"],
                f"我在本项目没找到叫「{assignee_name}」的可派人员。本项目可指派：{candidates}。请确认姓名后再说一次。",
            )
    if assignee_id is None:
        from app.services.permissions import project_members_with_permission
        rows = await project_members_with_permission(ctx.db, ctx.project_id, "task_receive")
        candidates = "、".join(f"{u.real_name}" for _m, u in rows[:8]) or "（本项目暂无可派人成员）"
        return _need_more(
            ["被指派人"],
            f"要指派给谁？本项目可指派：{candidates}。请说姓名。",
        )

    category = str(args.get("category") or "").strip()
    valid_cats = [c.value for c in TaskCategory]
    if category not in valid_cats:
        category = "其他事务" if "其他事务" in valid_cats else valid_cats[0]
    priority = str(args.get("priority") or "").strip()
    valid_pris = [p.value for p in TaskPriority]
    if priority not in valid_pris:
        priority = "中" if "中" in valid_pris else valid_pris[0]

    req = CreateTaskRequest(
        title=title[:200],
        description=str(args.get("description") or "").strip()[:2000] or None,
        assignee_id=assignee_id,
        category=category,
        priority=priority,
        notify_glasses=True,
    )
    from app.routers.task import create_task
    result = await create_task(req=req, user=ctx.user, db=ctx.db)

    from app.models.user import User as _User
    assignee = await ctx.db.get(_User, assignee_id)
    assignee_label = (assignee.real_name if assignee else None) or f"用户#{assignee_id}"
    await _audit(ctx.db, ctx.user, "agent_write", {
        "tool": "dispatch_task", "entity": "task_assignment", "id": result.get("task_id"),
    })
    await ctx.db.commit()

    task = await ctx.db.get(TaskAssignment, result.get("task_id"))
    return _ok(
        f"已派单给 {assignee_label}：{title}（任务 #{result.get('task_id')}，{category}，优先级「{priority}」）。对方会收到眼镜端与微信通知。",
        card={
            "kind": "task", "id": result.get("task_id"), "title": title[:60],
            "sub": f"已派给 {assignee_label}", "status": task.status if task else "待接单",
            "time": str(datetime.now().date()),
        },
        actions=[{"type": "navigate", "label": "查看我的派单", "url": "/pages/todo/index"}],
        undo=None,
        data={"task_id": result.get("task_id"), "assignee_id": assignee_id},
    )


def _provform_name_index() -> list[tuple[str, str]]:

    from app.services.form_registry import FORM_BY_CODE




    extra_aliases: dict[str, tuple[str, ...]] = {
        "anquan_jianli_rizhi": ("安全日志", "安全监理日记"),
        "jianli_riji": ("我的日记", "个人日记"),
    }
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for code, name in PROVFORM_CHOICES:
        for alias in (name, getattr(FORM_BY_CODE.get(code), "name", ""),
                      getattr(FORM_BY_CODE.get(code), "form_number", ""),
                      *extra_aliases.get(code, ())):
            alias = str(alias or "").strip()
            if alias and (alias, code) not in seen:
                seen.add((alias, code))
                pairs.append((alias, code))
    return pairs


def resolve_provform_form_code(raw: str) -> str | None:

    text = str(raw or "").strip()
    if not text:
        return None
    codes = {code for code, _name in PROVFORM_CHOICES}
    if text in codes:
        return text

    index = _provform_name_index()


    for alias, code in index:
        if alias == text:
            return code


    contained = [(len(alias), code) for alias, code in index if alias in text]
    if contained:
        return max(contained)[1]


    containing = [(len(alias), code) for alias, code in index if text in alias]
    if containing:
        return min(containing)[1]

    return None



_PROVFORM_WEEKDAY_CN = ("一", "二", "三", "四", "五", "六", "日")


def _provform_canon_to_key(form_code: str) -> dict[str, str]:

    from app.services.provform_schema import canonical_key, get_schema

    schema = get_schema(form_code)
    if not schema:
        return {}
    rev: dict[str, str] = {}
    for sec in schema.get("sections", []) or []:
        for f in sec.get("fields", []) or []:
            k = f.get("key")
            if k:
                rev.setdefault(canonical_key(form_code, k), k)
    return rev


def prefill_provform_date_weekday(form_code: str, fields: dict) -> dict:

    from app.services.period_report_service import now_cn

    canon_to_key = _provform_canon_to_key(form_code)
    if not canon_to_key:
        return dict(fields or {})

    out = dict(fields or {})
    date_key = canon_to_key.get("date")
    weekday_key = canon_to_key.get("weekday")

    target_date = now_cn().date()
    if date_key:
        given = str(out.get(date_key) or "").strip()
        if not given:
            out[date_key] = target_date.isoformat()
        else:
            parsed = _parse_date(given)
            if parsed:
                target_date = parsed
    if weekday_key and not str(out.get(weekday_key) or "").strip():
        out[weekday_key] = _PROVFORM_WEEKDAY_CN[target_date.weekday()]
    return out


async def prefill_provform_weather(ctx: ToolContext, form_code: str, fields: dict) -> dict:

    canon_to_key = _provform_canon_to_key(form_code)
    weather_key = canon_to_key.get("weather")
    out = dict(fields or {})
    if not weather_key or str(out.get(weather_key) or "").strip():
        return out


    from app.services.period_report_service import now_cn

    date_key = canon_to_key.get("date")
    target_date = now_cn().date()
    if date_key:
        parsed = _parse_date(str(out.get(date_key) or ""))
        if parsed:
            target_date = parsed

    try:
        from app.services.weather import daily_weather

        ex = await daily_weather(ctx.project, target_date)
        weather = str((ex or {}).get("weather") or "").strip()

        if weather and str((ex or {}).get("weather_source")) != "待补填":
            out[weather_key] = weather
    except Exception as exc:
        logger.warning("省统表天气预填失败（不影响建表）：%s", exc)
    return out


async def _create_provform_doc(ctx: ToolContext, args: dict) -> dict:
    form_code = str(args.get("form_code") or "").strip()
    if "30308" in form_code or "安全隐患整改通知" in form_code:
        return _ok(
            "安全隐患整改通知必须关联真实隐患记录，不能独立新建。请先创建/查询隐患，再要求我从该隐患生成 GDAQ30308。",
            ok=False,
        )
    code_map = {code: name for code, name in PROVFORM_CHOICES}
    if not form_code:
        names = "、".join(name for _c, name in PROVFORM_CHOICES[:6])



        return _need_more(
            ["表式"],
            f"请说明要建哪张省统表（如：{names} 等 {len(PROVFORM_CHOICES)} 类）。",
        )
    resolved = resolve_provform_form_code(form_code)
    if resolved is None:
        return _need_more(["表式"], f"未识别表式「{form_code}」，可选：" + "、".join(code_map.values()))
    form_code = resolved

    fields = args.get("fields") if isinstance(args.get("fields"), dict) else {}
    schema = provform_schema.get_schema(form_code)
    if not schema:
        return _ok("该表式暂不支持聊天创建，请到「工作记录 → +新建 → 省统表录入」操作。")



    fields = prefill_provform_date_weekday(form_code, fields)

    fields = await prefill_provform_weather(ctx, form_code, fields)

    check = provform_schema.validate_values(form_code, fields)
    if not check.get("ok", False):
        errs = check.get("errors") or []
        labels = [str(e.get("label") or e.get("key") or "") for e in errs]
        labels = [x for x in labels if x]
        detail = "；".join(
            f"{e.get('label') or e.get('key')}（{e.get('message')}）" for e in errs[:6]
        )


        missing_summary = "、".join(labels[:8]) if labels else "必填项"
        return _need_more(
            labels or ["必填项"],
            f"「{schema.get('name')}」还差这几栏：{missing_summary}。"
            f"你可以直接把现场情况或记录文字发给我，我帮你填进去；或者逐条告诉我补上。",
        )

    content = provform_schema.build_content_from_fields(
        form_code, fields, project_fields(ctx.project)
    )
    title = str(args.get("title") or "").strip() or f"{schema.get('name')}"
    doc = Document(
        doc_type=doc_type_for(form_code),
        doc_number=content.get("doc_number"),
        project_id=ctx.project_id,
        creator_id=ctx.user.id,
        status=DocStatus.DRAFT.value,
        title=title,
        content=content,
        form_code=form_code,
        section=str(content.get("section") or "") or None,
    )
    ctx.db.add(doc)
    await ctx.db.flush()
    await _audit(ctx.db, ctx.user, "agent_write", {
        "tool": "create_provform_doc", "entity": "document", "id": doc.id,
    })
    await ctx.db.commit()

    return _ok(
        f"已创建省统表文书「{title}」#{doc.id}（{schema.get('name')}），编号 {doc.doc_number or '待生成'}。可在「文书」页导出 docx。",
        card={
            "kind": "document", "id": doc.id, "title": title,
            "sub": str(schema.get("name") or ""), "status": doc.status,
            "time": str(datetime.now().date()),
        },
        cards=[{
            "kind": "document", "id": doc.id, "title": title,
            "sub": str(schema.get("name") or ""), "status": doc.status,
            "time": str(datetime.now().date()),
        }],
        actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}],
        undo={"tool": "create_provform_doc", "entity": "document", "id": doc.id},
        data={"doc_id": doc.id},
    )


async def _generate_document(ctx: ToolContext, args: dict) -> dict:

    period = str(args.get("period") or "").strip()
    period_map = {"day": "day", "日": "day", "日志": "day", "监理日志": "day",
                  "week": "week", "周": "week", "周报": "week",
                  "month": "month", "月": "month", "月报": "month"}




    form_code = str(args.get("form_code") or "").strip() or None
    if form_code:
        form_code = resolve_provform_form_code(form_code) or form_code
    if period in period_map or form_code == "jianli_riji":
        from app.services.period_report_service import generate_aggregate_doc, now_cn



        if form_code == "jianli_riji":
            diary_date = str(args.get("date") or "").strip()
            try:
                target = (
                    datetime.strptime(diary_date, "%Y-%m-%d").date()
                    if diary_date else now_cn().date()
                )
            except ValueError:
                return _need_more(["date"], "日期格式不对，请给 YYYY-MM-DD 或直接说「生成我的监理日记」。")
            from app.services.daily_diary_service import generate_auto_diary
            try:
                result = await generate_auto_diary(
                    ctx.db, ctx.project_id, ctx.user.id, target,
                    force=False, trigger="agent",
                )
                if result.get("skipped"):
                    return _ok(
                        f"已生成你的监理日记（{target.isoformat()}）："
                        f"#{result.get('doc_id') or '见文书列表'}，此前已有同日成品，未重复建件。"
                        "夜间定时任务会自动生成刚结束自然日的日记。"
                    )
            except (ValueError, RuntimeError, OSError) as exc:
                return _ok(f"监理日记生成失败：{exc}。可到「省统表录入」核对记录后重试。")
            doc_id = result.get("doc_id")
            await _audit(ctx.db, ctx.user, "agent_write", {
                "tool": "generate_document", "entity": "document", "id": doc_id,
            })
            await ctx.db.commit()
            return _ok(
                f"已生成你的「监理日记」#{doc_id}（{result.get('doc_number') or '编号待生成'}），"
                f"已归档到资料库「工作记录与表单/监理日记」，可在「文书」页导出。",
                card={"kind": "document", "id": doc_id, "title": result.get("title") or "",
                      "sub": "监理日记", "status": "草稿", "time": str(datetime.now().date())},
                cards=[{"kind": "document", "id": doc_id, "title": result.get("title") or "",
                        "sub": "监理日记", "status": "草稿", "time": str(datetime.now().date())}],
                actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}],
                undo={"tool": "generate_document", "entity": "document", "id": doc_id},
                data=result,
            )


        if period == "day" and (
            not form_code or form_code in ("gd_b_220_rizhi", "监理日志")
        ):
            return _ok(
                "监理日志由系统每天凌晨自动生成：先给每位有工作记录的成员生成个人日记，"
                "再汇总成全项目一份日志，不需要手动生成。"
                "你现在可以查看「文书」里的历史日志；当天记录请继续在「工作记录」维护。"
            )

        raw_extra = args.get("extra_fields")
        extra_fields = {}
        if isinstance(raw_extra, dict):
            ef_form = form_code or "gd_b_220_rizhi"
            extra_fields = (
                normalize_extra_fields({"extra_fields": raw_extra}, ef_form).get("extra_fields") or {}
            )




        _code_for_narrative = form_code or "gd_b_220_rizhi"
        _is_rizhi = (
            "日志" in _code_for_narrative
            or "日记" in _code_for_narrative
            or _code_for_narrative in ("gd_b_220_rizhi", "anquan_jianli_rizhi")
        )
        narrative = ctx.message if (_is_rizhi and len(ctx.message or "") > 40) else None
        try:
            result = await generate_aggregate_doc(
                ctx.db, ctx.project_id, period_map[period],
                str(args.get("date") or "") or None,
                form_code=form_code or None,
                extra_fields=extra_fields or None,
                use_llm=True, supervisor=ctx.user, force=True,
                narrative=narrative,
            )
        except (ValueError, RuntimeError, OSError) as exc:


            return _ok(f"聚合生成失败：{exc}。可到「省统表录入」核对记录后重试。")
        doc_id = result.get("doc_id")
        await _audit(ctx.db, ctx.user, "agent_write", {
            "tool": "generate_document", "entity": "document", "id": doc_id,
        })
        await ctx.db.commit()
        return _ok(
            f"已生成「{result.get('form_name') or '监理文书'}」#{doc_id}（{result.get('doc_number') or '编号待生成'}），可在「文书」页导出 docx。",
            card={"kind": "document", "id": doc_id, "title": result.get("title") or "",
                  "sub": result.get("form_name") or "", "status": "草稿",
                  "time": str(datetime.now().date())},
            cards=[{"kind": "document", "id": doc_id, "title": result.get("title") or "",
                    "sub": result.get("form_name") or "", "status": "草稿",
                    "time": str(datetime.now().date())}],
            actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}],
            undo={"tool": "generate_document", "entity": "document", "id": doc_id},
            data=result,
        )




    record_id = args.get("record_id")
    stmt = select(WorkRecord).where(WorkRecord.project_id == ctx.project_id)
    if record_id not in (None, ""):
        try:
            stmt = stmt.where(WorkRecord.id == int(record_id))
        except (TypeError, ValueError):
            return _need_more(["记录编号"], f"没看懂记录编号「{record_id}」，请换成数字或说「生成监理日志」。")
    else:
        stmt = stmt.where(WorkRecord.creator_id == ctx.user.id).order_by(WorkRecord.id.desc())
    record = (await ctx.db.execute(stmt.limit(1))).scalar_one_or_none()
    if record is not None and record.creator_id != ctx.user.id and not ctx.user.has_permission("task_manage"):
        record = None
    if record is None:
        return _ok("你还没有工作记录，先在「工作记录 → +新建」建一条，再说「生成监理日志」。")

    from app.routers.form_doc import generate_form_from_record
    try:
        doc, spec, content = await generate_form_from_record(
            ctx.db, ctx.user, ctx.project, record, form_code, None
        )
    except Exception as exc:
        logger.warning("聊天生成文书失败: %s", type(exc).__name__)
        return _ok(f"生成失败：{getattr(exc, 'detail', None) or exc}。可到「工作记录」页选中记录后手动生成。")
    await _audit(ctx.db, ctx.user, "agent_write", {
        "tool": "generate_document", "entity": "document", "id": doc.id,
    })
    await ctx.db.commit()
    from app.services.project_archive import sync_document_to_project_archive
    await sync_document_to_project_archive(ctx.db, doc, ctx.user)
    await ctx.db.commit()

    return _ok(
        f"已基于记录 #{record.id}（{record.record_type}）生成「{spec.name}」#{doc.id}，编号 {content.get('doc_number')}。",
        card={"kind": "document", "id": doc.id, "title": doc.title,
              "sub": spec.name, "status": doc.status, "time": str(datetime.now().date())},
        cards=[{"kind": "document", "id": doc.id, "title": doc.title,
                "sub": spec.name, "status": doc.status, "time": str(datetime.now().date())}],
        actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}],
        undo={"tool": "generate_document", "entity": "document", "id": doc.id},
        data={"doc_id": doc.id, "record_id": record.id},
    )


async def _prepare_business_object_delete(
    db, object_type: str, object_id: int, actor_id: int
) -> None:

    from app.services.collaboration import cancel_action_items

    await cancel_action_items(
        db,
        object_type=object_type,
        object_id=object_id,
        actor_id=actor_id,
        detail="业务对象已由智能体撤销",
    )
    if object_type == "document":
        from app.services.project_archive import detach_project_archive_copy

        await detach_project_archive_copy(db, object_id)


async def undo_entity(ctx: ToolContext, entity: str, obj_id: int) -> dict:

    entity = (entity or "").strip()
    label = {"work_record": "工作记录", "parallel_inspection": "平行检验记录", "hazard": "隐患记录", "document": "文书"}.get(entity, entity)

    if entity == "work_record":
        obj = await ctx.db.get(WorkRecord, obj_id)
        if obj is None or obj.creator_id != ctx.user.id:
            return _ok("这条记录已不存在或不属于你，无需撤销。")
        if obj.created_at and datetime.now() - obj.created_at > timedelta(hours=24):
            return _ok("这条记录创建已超过 24 小时，为安全起见不再自动撤销，请到页面手动处理。")
        await ctx.db.execute(sql_text(
            "UPDATE task_assignments SET work_record_id = NULL WHERE work_record_id = :rid"
        ), {"rid": obj_id})
        await _prepare_business_object_delete(
            ctx.db, "work_record", obj_id, ctx.user.id
        )
        await ctx.db.delete(obj)
    elif entity == "parallel_inspection":
        obj = await ctx.db.get(ParallelInspection, obj_id)
        if obj is None or obj.user_id != ctx.user.id:
            return _ok("这条平行检验记录已不存在或不属于你，无需撤销。")
        if obj.created_at and datetime.now() - obj.created_at > timedelta(hours=24):
            return _ok("这条记录创建已超过 24 小时，为安全起见不再自动撤销，请到页面手动处理。")
        if obj.generated_doc_id:
            doc = await ctx.db.get(Document, obj.generated_doc_id)
            if doc and doc.status != DocStatus.DRAFT.value:
                return _ok("这条记录已进入文书流程，不能撤销。")
            if doc:
                obj.generated_doc_id = None
                await ctx.db.flush()
                await _prepare_business_object_delete(
                    ctx.db, "document", doc.id, ctx.user.id
                )
                await ctx.db.delete(doc)
        await ctx.db.delete(obj)
        await _audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_entity", "entity": entity, "id": obj_id})
        await ctx.db.commit()
        return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})
    if entity == "hazard":
        obj = await ctx.db.get(Hazard, obj_id)
        if obj is None or obj.reporter_id != ctx.user.id:
            return _ok("这条隐患已不存在或不属于你，无需撤销。")
        if obj.created_at and datetime.now() - obj.created_at > timedelta(hours=24):
            return _ok("这条隐患创建已超过 24 小时，为安全起见不再自动撤销，请到页面手动处理。")
        await ctx.db.execute(sql_text(
            "UPDATE image_records SET hazard_id = NULL WHERE hazard_id = :hid"
        ), {"hid": obj_id})
        await ctx.db.execute(sql_text(
            "UPDATE rectifications SET hazard_id = NULL WHERE hazard_id = :hid"
        ), {"hid": obj_id})
        await ctx.db.delete(obj)
        await _audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_entity", "entity": entity, "id": obj_id})
        await ctx.db.commit()
        return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})
    if entity == "document":
        obj = await ctx.db.get(Document, obj_id)
        if obj is None or obj.creator_id != ctx.user.id:
            return _ok("这份文书已不存在或不属于你，无需撤销。")
        if obj.status != DocStatus.DRAFT.value:
            return _ok(f"这份文书当前状态为「{obj.status}」，已进入流程不能撤销。")
        await ctx.db.execute(sql_text(
            "UPDATE work_records SET generated_doc_id = NULL WHERE generated_doc_id = :did"
        ), {"did": obj_id})
        await _prepare_business_object_delete(
            ctx.db, "document", obj_id, ctx.user.id
        )
        await ctx.db.delete(obj)
        await _audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_entity", "entity": entity, "id": obj_id})
        await ctx.db.commit()
        return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})
    return _ok(f"「{label}」类型暂不支持撤销。")


async def _undo_last_action(ctx: ToolContext, args: dict) -> dict:

    audits = (await ctx.db.execute(
        select(SecurityAudit)
        .where(SecurityAudit.user_id == ctx.user.id, SecurityAudit.action == "agent_write")
        .order_by(SecurityAudit.id.desc())
        .limit(10)
    )).scalars().all()
    undone = {
        (json.loads(a.detail or "{}").get("entity"), json.loads(a.detail or "{}").get("id"))
        for a in (await ctx.db.execute(
            select(SecurityAudit).where(
                SecurityAudit.user_id == ctx.user.id, SecurityAudit.action == "agent_undo"
            ).order_by(SecurityAudit.id.desc()).limit(10)
        )).scalars().all()
    }
    target = None
    for a in audits:
        try:
            detail = json.loads(a.detail or "{}")
        except ValueError:
            continue
        key = (detail.get("entity"), detail.get("id"))
        if key in undone or not key[0] or key[1] is None:
            continue
        if a.created_at and datetime.now() - a.created_at > timedelta(hours=24):
            continue
        target = detail
        break
    if target is None:
        return _ok("没有找到可撤销的聊天创建记录（只支持撤销 24 小时内由聊天新建的记录/隐患/文书）。")

    entity, obj_id = target["entity"], int(target["id"])
    label = {"work_record": "工作记录", "parallel_inspection": "平行检验记录", "hazard": "隐患记录", "document": "文书"}.get(entity, entity)
    if entity == "work_record":
        obj = await ctx.db.get(WorkRecord, obj_id)
        if obj is None or obj.creator_id != ctx.user.id:
            return _ok(f"这条{label}已不存在或不属于你，无需撤销。")

        await ctx.db.execute(sql_text(
            "UPDATE task_assignments SET work_record_id = NULL WHERE work_record_id = :rid"
        ), {"rid": obj_id})
        await _prepare_business_object_delete(
            ctx.db, "work_record", obj_id, ctx.user.id
        )
        await ctx.db.delete(obj)
    elif entity == "parallel_inspection":
        obj = await ctx.db.get(ParallelInspection, obj_id)
        if obj is None or obj.user_id != ctx.user.id:
            return _ok(f"这条{label}已不存在或不属于你，无需撤销。")
        if obj.created_at and datetime.now() - obj.created_at > timedelta(hours=24):
            return _ok(f"这条{label}创建已超过 24 小时，为安全起见不再自动撤销，请到页面手动处理。")
        if obj.generated_doc_id:
            doc = await ctx.db.get(Document, obj.generated_doc_id)
            if doc and doc.status != DocStatus.DRAFT.value:
                return _ok(f"这条{label}已进入文书流程，不能撤销。")
            if doc:
                obj.generated_doc_id = None
                await ctx.db.flush()
                await _prepare_business_object_delete(
                    ctx.db, "document", doc.id, ctx.user.id
                )
                await ctx.db.delete(doc)
        await ctx.db.delete(obj)
    elif entity == "hazard":
        obj = await ctx.db.get(Hazard, obj_id)
        if obj is None or obj.reporter_id != ctx.user.id:
            return _ok(f"这条{label}已不存在或不属于你，无需撤销。")
        await ctx.db.execute(sql_text(
            "UPDATE image_records SET hazard_id = NULL WHERE hazard_id = :hid"
        ), {"hid": obj_id})
        await ctx.db.execute(sql_text(
            "UPDATE rectifications SET hazard_id = NULL WHERE hazard_id = :hid"
        ), {"hid": obj_id})
        await ctx.db.delete(obj)
    elif entity == "document":
        obj = await ctx.db.get(Document, obj_id)
        if obj is None or obj.creator_id != ctx.user.id or obj.status != DocStatus.DRAFT.value:
            return _ok(f"这份{label}已不存在、不属于你，或已进入审批流程，不能撤销。")
        await ctx.db.execute(sql_text(
            "UPDATE work_records SET generated_doc_id = NULL WHERE generated_doc_id = :did"
        ), {"did": obj_id})
        await _prepare_business_object_delete(
            ctx.db, "document", obj_id, ctx.user.id
        )
        await ctx.db.delete(obj)
    else:
        return _ok("这条记录类型暂不支持撤销。")

    await _audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_last_action", "entity": entity, "id": obj_id})
    await ctx.db.commit()
    return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})






async def _query_work_records(ctx: ToolContext, args: dict) -> dict:

    stmt = select(WorkRecord).where(
        WorkRecord.project_id == ctx.project_id,
        WorkRecord.creator_id == ctx.user.id,
    )
    section = str(args.get("section") or "").strip()
    if section:
        stmt = stmt.where(WorkRecord.section.like(f"%{section}%"))
    keyword = str(args.get("keyword") or "").strip()
    if keyword:
        stmt = stmt.where(WorkRecord.work_content.like(f"%{keyword}%"))
    rtype = str(args.get("record_type") or "").strip()
    if rtype:
        norm = _norm_record_type(rtype)
        if norm:
            stmt = stmt.where(WorkRecord.record_type == norm)
        elif "待定" in rtype:
            stmt = stmt.where(WorkRecord.record_type == "待定")
    total = len((await ctx.db.execute(stmt)).scalars().all())
    rows = (await ctx.db.execute(stmt.order_by(WorkRecord.id.desc()).limit(10))).scalars().all()
    if not rows:
        return _ok("当前项目没有符合条件的工作记录。可以说「记一条巡视：3号楼二层钢筋绑扎，天气晴」。")
    lines = [f"共 {total} 条工作记录，最近 {len(rows)} 条："]
    for r in rows:
        where = " ".join(x for x in (r.section, r.location) if x) or "未填写区域"
        lines.append(f"{r.id}. [{r.record_type}] {where} {r.status}｜{(r.work_content or '')[:40]}")
    return _ok("\n".join(lines), cards=[{
        "kind": "work_record", "id": r.id, "title": f"{r.record_type}记录",
        "sub": " ".join(x for x in (r.section, r.location) if x) or "未填写区域",
        "status": r.status, "time": str(r.record_date or ""),
    } for r in rows], actions=[{"type": "navigate", "label": "查看工作记录", "url": "/pages/work/index"}])


async def _query_hazards(ctx: ToolContext, args: dict) -> dict:
    stmt = select(Hazard).where(Hazard.project_id == ctx.project_id)
    status = str(args.get("status") or "").strip()
    if status:
        stmt = stmt.where(Hazard.status.like(f"%{status}%"))
    section = str(args.get("section") or "").strip()
    if section:
        stmt = stmt.where(Hazard.section.like(f"%{section}%"))
    rows = (await ctx.db.execute(stmt.order_by(Hazard.id.desc()).limit(10))).scalars().all()
    total = len((await ctx.db.execute(stmt)).scalars().all())
    if not rows:
        return _ok("当前项目没有符合条件的隐患记录。")
    lines = [f"共 {total} 条隐患，最近 {len(rows)} 条："]
    for h in rows:
        lines.append(f"{h.id}. {h.risk_status or ''}｜{(h.top1_risk or '')[:40]}｜{h.section or ''} {h.location or ''}｜{h.status}｜闭环阶段：{('已回复' if h.reply_doc_id else '已发整改通知' if (h.rectification_doc_id or h.rectify_doc_id) else '未发整改通知')}")
    return _ok("\n".join(lines), cards=[{
        "kind": "hazard", "id": h.id, "title": h.top1_risk or "隐患",
        "sub": " ".join(x for x in (h.section, h.location) if x) or "未填写位置",
        "status": h.status, "time": str(h.created_at.date() if h.created_at else ""),
    } for h in rows], actions=[{"type": "navigate", "label": "查看隐患", "url": "/pages/hazards/index"}])


async def _query_documents(ctx: ToolContext, args: dict) -> dict:
    stmt = select(Document).where(Document.project_id == ctx.project_id)
    doc_type = str(args.get("doc_type") or args.get("keyword") or "").strip()
    if doc_type:
        stmt = stmt.where(Document.doc_type.like(f"%{doc_type}%"))
    rows = (await ctx.db.execute(stmt.order_by(Document.id.desc()).limit(10))).scalars().all()
    total = len((await ctx.db.execute(stmt)).scalars().all())
    if not rows:
        return _ok("当前项目没有符合条件的文书。可以说「把最后一条记录生成监理日志」。")
    lines = [f"共 {total} 篇文书，最近 {len(rows)} 篇："]
    for d in rows:
        lines.append(f"{d.id}. {d.title}｜{d.doc_type}｜{d.status}｜{d.doc_number or '无编号'}")
    return _ok("\n".join(lines), cards=[{
        "kind": "document", "id": d.id, "title": d.title, "sub": d.doc_type,
        "status": d.status, "time": str(d.created_at.date() if d.created_at else ""),
    } for d in rows], actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}])








_FORM_LIKE_HINTS = (
    "验收记录", "检查记录", "旁站记录", "记录表", "表格模板", "表式",
    "填写示例", "操作指引", "台账", "本表一式", "工程项目名称",
    "验收部位", "编号：", "填表", "监理通知单", "监理日志", "举牌验收照片",
    "整改通知", "整改回复", "回复单", "隐患整改", "整改通知单",
    "GDAQ30308", "GDAQ20309", "复工",
)


def is_form_like_doc(hit: dict) -> bool:

    blob = " ".join(str(hit.get(k) or "") for k in ("name", "filename", "snippet"))
    return any(hint in blob for hint in _FORM_LIKE_HINTS)


async def _knowledge_search(ctx: ToolContext, args: dict) -> dict:
    from app.services import kb_search, rag_index

    query = str(args.get("query") or args.get("keyword") or "").strip()
    if not query:
        return _need_more(["检索关键词"], "想搜什么？给我关键词或一句话。")
    try:
        top_k = max(1, min(int(args.get("top_k") or 5), 10))
    except (TypeError, ValueError):
        top_k = 5
    allowed = set(await kb_search.accessible_kb_ids(ctx.db, int(ctx.user.id)))
    if not allowed:
        return _ok("你还没有可访问的资料库，先把员工总结/报表上传到资料库再搜。")
    kb_id = args.get("kb_id")
    if kb_id not in (None, ""):
        try:
            kb_id = int(kb_id)
        except (TypeError, ValueError):
            return _need_more(["资料库 id"], "资料库 id 不对，给我数字 id 或资料库名称。")
        if kb_id not in allowed:
            return _ok("这个资料库你不能访问。", ok=False)
    raw = await asyncio.to_thread(
        rag_index.search, query, top_k=top_k * 3,
        source_types=(rag_index.SOURCE_TYPE_KNOWLEDGE,),
        kb_id=kb_id if isinstance(kb_id, int) else None,
    )
    results = [item for item in raw if int(item.get("kb_id") or 0) in allowed][:top_k]
    if not results:
        return _ok(f"知识库里没有检索到「{query}」。可以换关键词、缩小资料库范围，或告诉我要找哪份材料。")
    lines = [f"知识库检索「{query}」："]
    citations = []
    for index, item in enumerate(results, 1):
        name = str(item.get("source_name") or item.get("source_id") or "")
        snippet = str(item.get("snippet") or item.get("content") or "").strip()
        lines.append(f"{index}. {name}\n   片段：{snippet[:500]}")
        citations.append({
            "kind": "knowledge",
            "kb_id": item.get("kb_id"),
            "source_name": name,
            "source_id": item.get("source_id"),
            "chunk_id": item.get("chunk_id"),
            "score": item.get("score"),
        })
    return _ok(
        "\n".join(lines),
        citations=citations,
        data={"query": query, "results": results},
    )


async def _knowledge_read(ctx: ToolContext, args: dict) -> dict:
    from app.services import kb_search, rag_index

    source_id = str(args.get("source_id") or "").strip()
    if not source_id:
        return _need_more(["source_id"], "要读哪份资料？先用 knowledge_search 拿到 source_id。")
    try:
        max_chars = int(args.get("max_chars") or 8000)
    except (TypeError, ValueError):
        max_chars = 8000
    doc = await asyncio.to_thread(rag_index.read_source, source_id, max_chars=max_chars)
    if not doc:
        return _ok("资料库里没有这份文档，可能已删除或索引未更新；可以重新搜索一次。")
    allowed = set(await kb_search.accessible_kb_ids(ctx.db, int(ctx.user.id)))
    if int(doc.get("kb_id") or 0) not in allowed:
        return _ok("这份资料你不能访问。", ok=False)
    name = str(doc.get("source_name") or source_id)
    text = str(doc.get("text") or "")
    return _ok(
        f"《{name}》全文（{doc.get('chunks')} 段）：\n{text[:max_chars]}",
        citations=[{
            "kind": "knowledge",
            "kb_id": doc.get("kb_id"),
            "source_name": name,
            "source_id": source_id,
            "chunk_id": None,
        }],
        data={"source_id": source_id, "source_name": name, "kb_id": doc.get("kb_id"), "chunks": doc.get("chunks")},
    )


async def _kb_template_get(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.template_get(
        str(args.get("record_type") or ""),
        str(args.get("project_type") or "市政"),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_rule_eval(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    facts = {
        "record_type": str(args.get("record_type") or ""),
        "project_type": str(args.get("project_type") or "市政"),
        "process": str(args.get("process") or ""),
    }
    result = runtime.rule_eval(facts)
    return _ok(result["reply"], data=result["data"], citations=result.get("citations") or [])


async def _kb_validate_draft(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    fields = args.get("fields") or {}
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except ValueError:
            return _need_more(["fields"], "fields 需要是 JSON 对象，例如 {\"工程名称\":\"沙盛四路\"}。")
    if not isinstance(fields, dict):
        return _need_more(["fields"], "fields 需要是 JSON 对象。")
    result = runtime.validate_draft(
        str(args.get("record_type") or ""),
        fields,
        str(args.get("text") or ""),
        str(args.get("project_type") or "市政"),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_record_resolve(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    text = str(args.get("text") or args.get("message") or "").strip()
    if not text:
        return _need_more(["材料或工序描述"], "给我一段材料/工序，我再判断记录类型。")
    result = runtime.record_resolve(text)
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_process_path(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    start = str(args.get("start") or "").strip()
    result = runtime.process_path(start)
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_knowledge_query(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    kind = str(args.get("kind") or "").strip()
    filters = args.get("filters") or {}
    if isinstance(filters, str):
        try:
            filters = json.loads(filters)
        except ValueError:
            return _need_more(["filters"], "filters 需要是 JSON 对象。")
    if not isinstance(filters, dict):
        return _need_more(["filters"], "filters 需要是 JSON 对象。")
    result = runtime.knowledge_query(kind, filters, int(args.get("limit") or 20))
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_case_match(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.case_match(
        str(args.get("process") or ""),
        str(args.get("record_type") or ""),
        str(args.get("text") or ""),
        int(args.get("limit") or 5),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_text_search(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.text_search(str(args.get("query") or ""), int(args.get("limit") or 10))
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_read_source(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    line = args.get("line")
    row = args.get("row")
    result = runtime.read_source(
        str(args.get("doc") or ""),
        int(line) if line is not None and str(line).isdigit() else None,
        str(args.get("sheet") or ""),
        int(row) if row is not None and str(row).isdigit() else None,
        int(args.get("limit") or 20),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_table_query(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.table_query(
        str(args.get("query") or ""),
        str(args.get("sheet") or ""),
        int(args.get("limit") or 20),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_approval_get(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.approval_get(
        str(args.get("kind") or ""),
        str(args.get("query") or ""),
        int(args.get("limit") or 10),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_approval_decide(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.approval_decide(
        str(args.get("record_type") or ""),
        str(args.get("project_type") or ""),
        args.get("facts") if isinstance(args.get("facts"), dict) else {},
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _read_spill(ctx: ToolContext, args: dict) -> dict:
    from app.services import tool_output

    spill_id = str(args.get("spill_id") or "").strip()
    result = tool_output.read_spill(
        spill_id,
        int(args.get("offset") or 0),
        int(args.get("limit") or 4000),
    )
    return _ok(result["reply"], ok=result["ok"], data=result)


async def _query_regulation(ctx: ToolContext, args: dict) -> dict:
    keyword = str(args.get("keyword") or args.get("question") or ctx.message or "").strip()
    if not keyword:
        return _need_more(["检索关键词"], "想查哪条规范？例如「模板支撑验收要求」。")




    from app.services import knowledge_service
    guide = None
    try:
        guide = knowledge_service.get_acceptance_guide(keyword)
    except Exception as exc:
        logger.warning("验收指引获取失败: %s", type(exc).__name__)

    FORM_CATEGORIES = {"省统表", "安全监理用表"}
    try:
        hits = knowledge_service.search_by_content(keyword) or []
    except Exception as exc:
        logger.warning("规范检索失败: %s", type(exc).__name__)
        hits = []
    regulation_hits = [
        h for h in hits
        if h.get("category") not in FORM_CATEGORIES and not is_form_like_doc(h)
    ]
    form_hits = [
        h for h in hits
        if h.get("category") in FORM_CATEGORIES or is_form_like_doc(h)
    ]

    topic_hit = bool(
        guide
        and guide.get("regulation_basis")
        and not str(guide["regulation_basis"][0]).startswith("请查询")
    )
    lines: list[str] = []
    citations: list[dict] = []
    if topic_hit:
        lines.append(f"「{keyword}」依据：{'；'.join(guide['regulation_basis'])}")
        if guide.get("key_points"):
            lines.append(f"验收要点：{'；'.join(guide['key_points'])}")
        if guide.get("steps"):
            lines.append("实施步骤：" + " → ".join(guide["steps"]))
        if guide.get("common_violations"):
            lines.append("常见问题：" + "、".join(guide["common_violations"]))
        for m in guide.get("matched_docs", [])[:3]:
            citations.append(_cite(
                len(citations) + 1, "regulation", m,
                sub="关联表式", target="/knowledge-base",
            ))


    if regulation_hits and not topic_hit:
        lines.append(f"与「{keyword}」相关的规范依据（{len(regulation_hits)} 条）：")
        for i, hit in enumerate(regulation_hits[:3], 1):
            name = hit.get("name") or hit.get("filename") or "规范"
            snippet = (hit.get("snippet") or "").strip().replace("\n", " ")
            lines.append(f"{i}. {name}：{snippet[:150]} [[{len(citations) + i}]]")
            citations.append(_cite(
                len(citations) + i, "regulation", str(name),
                sub="规范条文", snippet=snippet[:200], target="/knowledge-base",
                ref_id=hit.get("source_id") or hit.get("filename") or hit.get("name"),
            ))
    if not topic_hit and not regulation_hits:
        if form_hits:
            return _ok(
                f"资料库中与「{keyword}」相关的是表式/示例文件（{len(form_hits)} 份），不是规范条文。"
                "内置规范指引覆盖：模板、混凝土、钢筋、脚手架、深基坑、防水、电气、"
                "安全帽、临边洞口、临时用电；换个主题词再问，或到「资料库」查看表式。"
            )
        return _ok(
            f"没有检索到与「{keyword}」相关的规范条文。内置规范指引覆盖：模板、混凝土、"
            "钢筋、脚手架、深基坑、防水、电气、安全帽、临边洞口、临时用电；"
            "也可到「资料库」手动检索原文。"
        )
    lines.append("完整条文请到「资料库」检索原文。")
    return _ok("\n".join(lines), data={"count": len(regulation_hits)}, citations=citations)


async def _review_plan_doc(ctx: ToolContext, args: dict) -> dict:

    from app.services import severe_defect_review

    text = str(args.get("content") or args.get("plan_text") or ctx.message or "").strip()
    if not text:
        return _need_more(
            ["方案内容"], "请把专项施工方案正文粘贴给我（或上传方案文件），我按 80 条严重缺陷清单逐条帮你核对。"
        )
    work_type = str(args.get("work_type") or "").strip()
    try:
        report = await severe_defect_review.review_plan(text, work_type=work_type)
    except Exception as exc:
        logger.exception("方案审查失败")
        return _ok(f"方案审查暂时不可用（{type(exc).__name__}），请稍后重试。")

    if not report.get("ok"):
        return _ok(report.get("error") or "方案审查未能完成。")

    failed_items = [i for i in report["items"] if i.get("passed") is False]
    lines = [
        f"已按严重缺陷清单对照 {report['total_check']} 条适用条款审查，"
        f"发现严重缺陷 {report['failed']} 条，结论：{report['conclusion']}。",
        report.get("summary", ""),
    ]
    for i, item in enumerate(failed_items[:8], 1):
        problem = (item.get("problem") or "").strip()
        lines.append(
            f"{i}. 【{item.get('category')}】{item.get('clause')}"
            + (f"\n   → {problem}" if problem else "")
        )
    if len(failed_items) > 8:
        lines.append(f"……其余 {len(failed_items) - 8} 条未通过，见报告详情。")
    return _ok(
        "\n".join(line for line in lines if line.strip()),
        data=report,
        card={
            "type": "plan_review",
            "title": "专项施工方案审查报告",
            "conclusion": report["conclusion"],
            "failed": report["failed"],
            "total": report["total_check"],
            "items": report["items"],
        },
    )


async def _query_weather(ctx: ToolContext, args: dict) -> dict:
    target = _parse_date(args.get("date")) or datetime.now().date()
    try:
        from app.services import weather as weather_service
        data = await weather_service.daily_weather(ctx.project, target)
    except Exception as exc:
        logger.warning("天气查询失败: %s", type(exc).__name__)
        return _ok("天气服务暂时不可用，可手动填写天气。")
    if not data.get("weather"):
        return _ok(f"{target} 暂无气象数据（项目未配置坐标或供应商未开通），可手动填写天气。")
    return _ok(
        f"{target} 天气：{data.get('weather')}，{data.get('temp_low')}~{data.get('temp_high')}℃（来源：{data.get('weather_source')}）。",
        data=data,
    )


async def _navigate(ctx: ToolContext, args: dict) -> dict:
    raw = str(args.get("page") or args.get("target") or "").strip()
    url = _PAGE_ALIASES.get(raw)
    if url is None:
        for key, val in _PAGE_ALIASES.items():
            if key in raw:
                url, raw = val, key
                break
    if not url:
        return _ok("要打开哪个页面？可以说「打开工作记录」「打开隐患识别」「打开文书」「打开台账」「打开省统表录入」。")





    _NO_PROJECT_BLOCKED_PAGES = {
        "/pages/capture/index",
        "/pages/work/index",
        "/pages/hazards/index",
        "/pages/record-form/choose",
        "/pages/parallel/index",
    }
    if url in _NO_PROJECT_BLOCKED_PAGES and not getattr(ctx, "project_id", None):
        return _ok(
            "拍照和记录工序要先加入一个项目（记录必须挂在项目下）。"
            "点左上角「加入项目」填邀请码，加入后就能拍照记录了。"
        )





    return _ok(f"点下面「{raw}」按钮即可进入{raw}页面。", actions=[{"type": "navigate", "label": raw, "url": url}])











_PENDING_TTL = timedelta(hours=24)
def _project_condition(model, project_id: int | None):

    if project_id is None:
        return model.project_id.is_(None)
    return model.project_id == int(project_id)


async def record_conversation_message(db: AsyncSession, user_id: Any,
                                      conversation_id: str | None,
                                      message: str,
                                      images: list[str] | None = None,
                                      *,
                                      project_id: int | None = None,
                                      ) -> list[dict[str, str]]:

    if not user_id or not conversation_id:
        return []
    display_images = [
        str(url).strip() for url in (images or [])
        if isinstance(url, str) and str(url).strip()
    ][:9]
    stmt = select(AgentConversationMemory).where(
        AgentConversationMemory.user_id == int(user_id),
        AgentConversationMemory.conversation_id == conversation_id,
        _project_condition(AgentConversationMemory, project_id),
    )
    row = (await db.execute(stmt)).scalars().first()
    if row is None and project_id is not None:


        legacy = (await db.execute(select(AgentConversationMemory).where(
            AgentConversationMemory.user_id == int(user_id),
            AgentConversationMemory.conversation_id == conversation_id,
            AgentConversationMemory.project_id.is_(None),
        ))).scalars().first()
        if legacy is not None:
            legacy.project_id = int(project_id)
            row = legacy
            await db.execute(update(AgentConversationMessage).where(
                AgentConversationMessage.user_id == int(user_id),
                AgentConversationMessage.conversation_id == conversation_id,
                AgentConversationMessage.project_id.is_(None),
            ).values(project_id=int(project_id)))
    try:
        history = json.loads(row.messages_json or "[]") if row else []
    except (TypeError, ValueError):
        history = []
    history = history if isinstance(history, list) else []
    previous = [item for item in history if isinstance(item, dict) and item.get("text")]
    history = append_context_message({"messages": previous}, message).get("messages", [])
    if row is None:
        row = AgentConversationMemory(
            user_id=int(user_id), conversation_id=conversation_id,
            project_id=int(project_id) if project_id is not None else None,
        )
        db.add(row)
    row.messages_json = json.dumps(history, ensure_ascii=False)
    row.updated_at = datetime.now()

    try:
        from app.services import agent_session_events as _session_events

        _turn = await _session_events.current_turn(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id,
        )
        await _session_events.append_event(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id, type_="turn/start",
            data={"turn": _turn}, turn=_turn, source_kind="system",
        )
        await _session_events.append_event(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id, type_="user/message",
            data={"text": str(message or "").strip(), "source": "user"},
            turn=_turn, source_kind="user", surface_op="append",
        )
    except Exception:
        logger.warning("append user session event failed", exc_info=True)
    db.add(AgentConversationMessage(
        user_id=int(user_id), conversation_id=conversation_id,
        project_id=int(project_id) if project_id is not None else None,
        role="user", created_at=datetime.now(),
        content_json=json.dumps({
            "role": "user", "text": str(message or "").strip(),
            **({"images": display_images} if display_images else {}),
            "at": datetime.now().isoformat(timespec="seconds"),
        }, ensure_ascii=False),
    ))
    await db.commit()
    await _invalidate_summary_cache(user_id, project_id)
    current = str(message or "").strip()
    if current and history and history[-1].get("text") == current:
        history = history[:-1]





    try:
        display_rows = (await db.execute(select(AgentConversationMessage).where(
            AgentConversationMessage.user_id == int(user_id),
            AgentConversationMessage.conversation_id == conversation_id,
            _project_condition(AgentConversationMessage, project_id),
        ).order_by(AgentConversationMessage.id.asc()))).scalars().all()
        display = [
            {"role": row.role, "text": _conversation_content(row).get("text", "")}
            for row in display_rows
            if _conversation_content(row).get("text")
        ]
    except Exception:
        display = []
    if display:


        if display and display[-1].get("role") == "user" and display[-1].get("text") == current:
            display = display[:-1]
        return display
    return history


async def record_conversation_projection(
    db: AsyncSession,
    user_id: Any,
    conversation_id: str | None,
    role: str,
    text: str,
    *,
    project_id: int | None = None,
    client_turn_id: str | None = None,
    response: dict[str, Any] | None = None,
    images: list[str] | None = None,
) -> bool:
    """写历史投影，不写 session event；同一 client_turn_id+role 幂等。"""
    if not user_id or not conversation_id:
        return False
    normalized_turn = str(client_turn_id or "").strip()[:64]
    lock = None
    if normalized_turn:
        lock = _projection_locks.get(f"{int(user_id)}:{conversation_id}:{normalized_turn}")
        if lock is None:
            lock = asyncio.Lock()
            _projection_locks[f"{int(user_id)}:{conversation_id}:{normalized_turn}"] = lock
    if lock is None:
        return await _write_projection(
            db, user_id, conversation_id, role, text,
            project_id=project_id, client_turn_id=normalized_turn or None,
            response=response, images=images,
        )
    async with lock:
        return await _write_projection(
            db, user_id, conversation_id, role, text,
            project_id=project_id, client_turn_id=normalized_turn,
            response=response, images=images,
        )


async def _write_projection(
    db: AsyncSession,
    user_id: Any,
    conversation_id: str,
    role: str,
    text: str,
    *,
    project_id: int | None,
    client_turn_id: str | None,
    response: dict[str, Any] | None,
    images: list[str] | None,
) -> bool:
    if client_turn_id:
        try:
            async with db.begin_nested():
                db.add(AgentTurnReceipt(
                    user_id=int(user_id), conversation_id=conversation_id,
                    client_turn_id=client_turn_id, role=role,
                ))
                await db.flush()
        except IntegrityError:
            return False
    now = datetime.now()
    content: dict[str, Any] = {
        "role": role,
        "text": str(text or ""),
        "at": now.isoformat(timespec="seconds"),
    }
    display_images = [str(item).strip() for item in (images or []) if str(item).strip()][:9]
    if display_images:
        content["images"] = display_images
    if response is not None:
        content["response"] = response
    if client_turn_id:
        content["client_turn_id"] = client_turn_id
    db.add(AgentConversationMessage(
        user_id=int(user_id), conversation_id=conversation_id,
        project_id=int(project_id) if project_id is not None else None,
        role=role, content_json=json.dumps(content, ensure_ascii=False),
        created_at=now,
    ))
    return True


async def append_conversation_response(db: AsyncSession, user_id: Any,
                                       conversation_id: str | None,
                                       response: dict[str, Any],
                                       *,
                                       project_id: int | None = None) -> None:

    if not user_id or not conversation_id:
        return
    now = datetime.now()
    content = {
        "role": "assistant",
        "text": str(response.get("reply") or ""),
        "response": response,
        "at": now.isoformat(timespec="seconds"),
    }
    db.add(AgentConversationMessage(
        user_id=int(user_id), conversation_id=conversation_id,
        project_id=int(project_id) if project_id is not None else None,
        role="assistant", content_json=json.dumps(content, ensure_ascii=False),
        created_at=now,
    ))
    try:
        from app.services import agent_session_events as _session_events

        _events = await _session_events.load_events(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id,
        )
        _turn = next(
            (event.turn for event in reversed(_events)
             if event.type == "turn/start" and event.turn is not None),
            None,
        )
        await _session_events.append_event(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id, type_="assistant/message",
            data={
                "text": str(content.get("text") or ""),
                "tool": str(response.get("tool") or ""),
                "kind": str(response.get("kind") or ""),
            },
            turn=_turn, source_kind="agent", surface_op="append",
        )
        await _session_events.append_event(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id, type_="turn/end",
            data={"reason": "completed"}, turn=_turn, source_kind="system",
        )
    except Exception:
        logger.warning("append assistant session event failed", exc_info=True)
    await db.commit()
    await _invalidate_summary_cache(user_id, project_id)


def _conversation_content(row: AgentConversationMessage) -> dict[str, Any]:
    try:
        content = json.loads(row.content_json or "{}")
    except (TypeError, ValueError):
        content = {}
    if not isinstance(content, dict):
        content = {}
    content.setdefault("role", row.role)
    content.setdefault("text", "")
    content["at"] = row.created_at.isoformat(timespec="seconds") if row.created_at else ""
    content["id"] = int(row.id)
    return content


_SUMMARY_CACHE_CLIENT = None


async def _summary_cache_client():
    """会话列表缓存用 Redis；不可用时返回 None，功能自动回 DB。"""
    global _SUMMARY_CACHE_CLIENT
    from app.config import settings

    url = str(getattr(settings, "redis_url", "") or "")
    if not url or str(getattr(settings, "database_url", "") or "").startswith("sqlite"):
        return None
    if _SUMMARY_CACHE_CLIENT is None:
        import redis.asyncio as redis_asyncio

        _SUMMARY_CACHE_CLIENT = redis_asyncio.from_url(
            url, encoding="utf-8", decode_responses=True,
            socket_connect_timeout=1, socket_timeout=1,
        )
    return _SUMMARY_CACHE_CLIENT


def _summary_cache_scope(user_id: Any, project_id: int | None) -> str:
    return f"{int(user_id)}:{int(project_id) if project_id is not None else 0}"


async def _get_cached_summaries(user_id: Any, project_id: int | None, limit: int):
    from app.services import metrics

    client = await _summary_cache_client()
    if client is None:
        metrics.CACHE_EVENTS.labels("conversation_list", "disabled").inc()
        return None
    scope = _summary_cache_scope(user_id, project_id)
    try:
        version = await client.get(f"gdjl:conv:sumver:{scope}") or "0"
        raw = await client.get(f"gdjl:conv:sum:{scope}:{limit}:{version}")
        if raw is None:
            metrics.CACHE_EVENTS.labels("conversation_list", "miss").inc()
            return None
        data = json.loads(raw)
        if isinstance(data, list):
            metrics.CACHE_EVENTS.labels("conversation_list", "hit").inc()
            return data
        metrics.CACHE_EVENTS.labels("conversation_list", "error").inc()
        return None
    except Exception:
        metrics.CACHE_EVENTS.labels("conversation_list", "error").inc()
        return None


async def _set_cached_summaries(user_id: Any, project_id: int | None, limit: int, summaries: list[dict[str, Any]]) -> None:
    client = await _summary_cache_client()
    if client is None:
        return
    scope = _summary_cache_scope(user_id, project_id)
    try:
        version = await client.get(f"gdjl:conv:sumver:{scope}") or "0"
        await client.setex(
            f"gdjl:conv:sum:{scope}:{limit}:{version}", 5,
            json.dumps(summaries, ensure_ascii=False, default=str),
        )
    except Exception:
        pass


async def _invalidate_summary_cache(user_id: Any, project_id: int | None) -> None:
    client = await _summary_cache_client()
    if client is None:
        return
    scope = _summary_cache_scope(user_id, project_id)
    try:
        await client.incr(f"gdjl:conv:sumver:{scope}")
        await client.expire(f"gdjl:conv:sumver:{scope}", 86400)
    except Exception:
        pass


async def _get_cached_detail(user_id: Any, project_id: int | None, conversation_id: str,
                             limit: int, before_id: int | None):
    from app.services import metrics

    client = await _summary_cache_client()
    if client is None:
        metrics.CACHE_EVENTS.labels("conversation_detail", "disabled").inc()
        return None
    scope = _summary_cache_scope(user_id, project_id)
    try:
        version = await client.get(f"gdjl:conv:sumver:{scope}") or "0"
        before = int(before_id) if before_id is not None else 0
        raw = await client.get(
            f"gdjl:conv:detail:{scope}:{conversation_id}:{int(limit)}:{before}:{version}"
        )
        if raw is None:
            metrics.CACHE_EVENTS.labels("conversation_detail", "miss").inc()
            return None
        data = json.loads(raw)
        if isinstance(data, dict):
            metrics.CACHE_EVENTS.labels("conversation_detail", "hit").inc()
            return data
        metrics.CACHE_EVENTS.labels("conversation_detail", "error").inc()
        return None
    except Exception:
        metrics.CACHE_EVENTS.labels("conversation_detail", "error").inc()
        return None


async def _set_cached_detail(user_id: Any, project_id: int | None, conversation_id: str,
                             limit: int, before_id: int | None, payload: dict[str, Any]) -> None:
    client = await _summary_cache_client()
    if client is None:
        return
    scope = _summary_cache_scope(user_id, project_id)
    try:
        version = await client.get(f"gdjl:conv:sumver:{scope}") or "0"
        before = int(before_id) if before_id is not None else 0
        await client.setex(
            f"gdjl:conv:detail:{scope}:{conversation_id}:{int(limit)}:{before}:{version}",
            3, json.dumps(payload, ensure_ascii=False, default=str),
        )
    except Exception:
        pass


async def list_conversation_summaries(db: AsyncSession, user_id: Any,
                                      limit: int = 30,
                                      *,
                                      project_id: int | None = None,
                                      ) -> list[dict[str, Any]]:

    if not user_id:
        return []
    capped_limit = max(1, min(int(limit or 30), 100))
    cached = await _get_cached_summaries(user_id, project_id, capped_limit)
    if cached is not None:
        return cached
    latest_ids = select(
        func.max(AgentConversationMessage.id).label("max_id")
    ).where(
        AgentConversationMessage.user_id == int(user_id),
        _project_condition(AgentConversationMessage, project_id),
    ).group_by(
        AgentConversationMessage.conversation_id
    ).subquery()
    latest_rows = (await db.execute(select(AgentConversationMessage).join(
        latest_ids, AgentConversationMessage.id == latest_ids.c.max_id,
    ).order_by(AgentConversationMessage.created_at.desc()).limit(capped_limit))).scalars().all()
    conversation_ids = [row.conversation_id for row in latest_rows]
    rows = []
    if conversation_ids:
        rows = (await db.execute(select(AgentConversationMessage).where(
            AgentConversationMessage.user_id == int(user_id),
            _project_condition(AgentConversationMessage, project_id),
            AgentConversationMessage.conversation_id.in_(conversation_ids),
        ).order_by(AgentConversationMessage.id.asc()))).scalars().all()
    buckets: dict[str, list[AgentConversationMessage]] = {}
    for row in rows:
        buckets.setdefault(row.conversation_id, []).append(row)
    summaries: list[dict[str, Any]] = []
    for latest in latest_rows:
        messages = buckets.get(latest.conversation_id, [])
        first_text = ""
        for item in messages:
            if item.role != "user":
                continue
            text = _conversation_content(item).get("text", "")
            if text:
                first_text = text
                break
        title = str(first_text or "新对话").strip().replace("\n", " ")[:40]
        summaries.append({
            "conversation_id": latest.conversation_id,
            "title": title,
            "message_count": len(messages),
            "updated_at": latest.created_at.isoformat(timespec="seconds"),
            "updatedAt": latest.created_at.strftime("%m/%d %H:%M"),
        })


    known_ids = {item["conversation_id"] for item in summaries}
    memory_rows = (await db.execute(select(AgentConversationMemory).where(
        AgentConversationMemory.user_id == int(user_id),
        _project_condition(AgentConversationMemory, project_id),
    ).order_by(AgentConversationMemory.updated_at.desc()).limit(capped_limit))).scalars().all()
    for memory in memory_rows:
        if memory.conversation_id in known_ids:
            continue
        try:
            legacy = json.loads(memory.messages_json or "[]")
        except (TypeError, ValueError):
            legacy = []
        legacy_messages = [
            item for item in legacy
            if isinstance(item, dict) and str(item.get("text") or "").strip()
        ]
        if not legacy_messages:
            continue
        summaries.append({
            "conversation_id": memory.conversation_id,
            "title": str(legacy_messages[0].get("text") or "新对话").replace("\n", " ")[:40],
            "message_count": len(legacy_messages),
            "updated_at": memory.updated_at.isoformat(timespec="seconds"),
            "updatedAt": memory.updated_at.strftime("%m/%d %H:%M"),
        })
    summaries.sort(key=lambda item: item["updated_at"], reverse=True)
    result = summaries[:capped_limit]
    await _set_cached_summaries(user_id, project_id, capped_limit, result)
    return result


async def get_conversation_detail(db: AsyncSession, user_id: Any,
                                  conversation_id: str,
                                  *,
                                  project_id: int | None = None,
                                  limit: int | None = None,
                                  before_id: int | None = None,
                                  ) -> dict[str, Any] | None:

    if not user_id or not conversation_id:
        return None
    conditions = (
        AgentConversationMessage.user_id == int(user_id),
        _project_condition(AgentConversationMessage, project_id),
        AgentConversationMessage.conversation_id == conversation_id,
    )
    page_size = max(1, min(int(limit), 100)) if limit else 0
    cached = await _get_cached_detail(user_id, project_id, conversation_id, page_size, before_id)
    if cached is not None:
        return cached
    if page_size:
        query = select(AgentConversationMessage).where(*conditions).order_by(
            AgentConversationMessage.id.desc(),
        ).limit(page_size)
        if before_id is not None:
            query = query.where(AgentConversationMessage.id < int(before_id))
        page = list((await db.execute(query)).scalars().all())
        page.reverse()
        total = int(await db.scalar(
            select(func.count()).select_from(AgentConversationMessage).where(*conditions)
        ) or 0)
        rows = page
    else:
        rows = list((await db.execute(select(AgentConversationMessage).where(
            *conditions,
        ).order_by(AgentConversationMessage.id.asc()))).scalars().all())
        total = len(rows)

    messages = [_conversation_content(row) for row in rows]
    if not messages:
        # 分页空页不是“没有消息表”，不能回退到 legacy memory：
        # before_id 翻过头时 total 仍 >0，应直接返回 None。
        if page_size and total > 0:
            return None

        memory = (await db.execute(select(AgentConversationMemory).where(
            AgentConversationMemory.user_id == int(user_id),
            _project_condition(AgentConversationMemory, project_id),
            AgentConversationMemory.conversation_id == conversation_id,
        ))).scalars().first()
        if memory:
            try:
                legacy = json.loads(memory.messages_json or "[]")
            except (TypeError, ValueError):
                legacy = []
            messages = [
                {"role": "user", "text": str(item.get("text") or ""), "at": str(item.get("at") or "")}
                for item in legacy if isinstance(item, dict) and item.get("text")
            ]
        total = len(messages)
    if not messages:
        return None
    first_user_row = (await db.execute(
        select(AgentConversationMessage).where(
            *conditions, AgentConversationMessage.role == "user",
        ).order_by(AgentConversationMessage.id.asc()).limit(1)
    )).scalars().first()
    first_user = _conversation_content(first_user_row) if first_user_row else {}
    last = messages[-1]
    updated_at = str(last.get("at") or "")
    oldest_id = int(rows[0].id) if rows else None
    has_more = False
    if page_size and oldest_id is not None:
        if before_id is None:
            has_more = total > len(page)
        elif len(page) < page_size:
            has_more = False
        else:
            has_more = bool(await db.scalar(
                select(func.count()).select_from(AgentConversationMessage).where(
                    *conditions, AgentConversationMessage.id < oldest_id,
                )
            ))
    payload = {
        "conversation_id": conversation_id,
        "title": str(first_user.get("text") or "新对话").replace("\n", " ")[:40],
        "message_count": total,
        "updated_at": updated_at,
        "messages": messages,
        "has_more": has_more,
        "oldest_message_id": oldest_id,
    }
    await _set_cached_detail(user_id, project_id, conversation_id, page_size, before_id, payload)
    return payload


async def delete_conversation(db: AsyncSession, user_id: Any,
                              conversation_id: str,
                              *,
                              project_id: int | None = None) -> bool:

    if not user_id or not conversation_id:
        return False
    result = await db.execute(delete(AgentConversationMessage).where(
        AgentConversationMessage.user_id == int(user_id),
        _project_condition(AgentConversationMessage, project_id),
        AgentConversationMessage.conversation_id == conversation_id,
    ))
    await db.execute(delete(AgentConversationMemory).where(
        AgentConversationMemory.user_id == int(user_id),
        _project_condition(AgentConversationMemory, project_id),
        AgentConversationMemory.conversation_id == conversation_id,
    ))
    await db.commit()
    await _invalidate_summary_cache(user_id, project_id)
    return bool(result.rowcount)


def merge_args(pending_args: dict | None, new_args: dict | None) -> dict:

    merged: dict[str, Any] = dict(pending_args or {})
    for key, value in (new_args or {}).items():
        if str(value if value is not None else "").strip():
            merged[key] = value

    old_extra = (pending_args or {}).get(_EXTRA_ARG)
    new_extra = (new_args or {}).get(_EXTRA_ARG)
    if isinstance(old_extra, dict) or isinstance(new_extra, dict):
        merged[_EXTRA_ARG] = {**(old_extra or {}), **(new_extra or {})}
    return merged


def _draft_clean_args(args: dict | None) -> dict:

    return {k: v for k, v in (args or {}).items()
            if str(v if v is not None else "").strip()}


async def _draft_row(db: AsyncSession, user_id: Any, tool: str,
                     conversation_id: str | None = None,
                     project_id: int | None = None,
                     ) -> AgentDraft | AgentConversationDraft | None:
    model = AgentConversationDraft if conversation_id else AgentDraft
    stmt = select(model).where(model.user_id == int(user_id), model.tool == tool)
    if conversation_id:
        stmt = stmt.where(model.conversation_id == conversation_id)
        if project_id is not None:
            stmt = stmt.where(model.project_id == int(project_id))
    else:
        stmt = stmt.where(_project_condition(model, project_id))
    return (await db.execute(stmt)).scalars().first()


async def _drop_stale_legacy_drafts(db: AsyncSession, user_id: Any, tool: str,
                                    project_id: int | None) -> None:

    conditions = [AgentDraft.user_id == int(user_id), AgentDraft.tool == tool]
    if project_id is None:
        conditions.append(AgentDraft.project_id.is_not(None))
    else:
        conditions.append(AgentDraft.project_id != int(project_id))
    rows = (await db.execute(select(AgentDraft).where(*conditions))).scalars().all()
    for row in rows:
        await db.delete(row)
    if rows:
        await db.flush()


async def stash_pending(db: AsyncSession, user_id: Any, tool: str,
                        args: dict | None, missing: list[str] | None,
                        *, message: str = "",
                        fact_args: dict | None = None,
                        conversation_id: str | None = None,
                        project_id: int | None = None) -> None:

    if not user_id or not tool:
        return
    row = await _draft_row(db, user_id, tool, conversation_id, project_id)
    if row is None:
        if conversation_id:
            row = AgentConversationDraft(
                user_id=int(user_id), conversation_id=conversation_id, tool=tool,
                project_id=int(project_id) if project_id is not None else None,
            )
        else:
            await _drop_stale_legacy_drafts(db, user_id, tool, project_id)
            row = AgentDraft(
                user_id=int(user_id), tool=tool,
                project_id=int(project_id) if project_id is not None else None,
            )
        db.add(row)
    clean_args = _draft_clean_args(args)
    try:
        old_args = json.loads(row.args_json or "{}")
    except (TypeError, ValueError):
        old_args = {}
    old_context = old_args.pop("_context", {}) if isinstance(old_args, dict) else {}
    if not isinstance(old_context, dict):
        old_context = {}
    old_facts = old_context.get("facts") if isinstance(old_context.get("facts"), list) else []



    model_facts = extract_user_facts(
        _draft_clean_args(fact_args) if fact_args is not None else clean_args,
        message_ref=message,
    )
    explicit_facts = extract_explicit_message_facts(message, message_ref=message)
    facts = merge_user_facts(old_facts, model_facts + explicit_facts)
    context = {
        "facts": facts,
        "version": int(old_context.get("version") or 0) + 1,
        "last_message": message[:2000] if message else old_context.get("last_message", ""),
    }
    context = append_context_message(context | {"messages": old_context.get("messages", [])}, message)
    clean_args["_context"] = context
    row.args_json = json.dumps(clean_args, ensure_ascii=False)
    row.missing_json = json.dumps([str(x) for x in (missing or [])], ensure_ascii=False)
    row.updated_at = datetime.now()
    await db.commit()


async def get_pending(db: AsyncSession, user_id: Any,
                      tool: str | None = None,
                      conversation_id: str | None = None,
                      *,
                      project_id: int | None = None) -> tuple[str, dict] | None:

    if not user_id:
        return None
    model = AgentConversationDraft if conversation_id else AgentDraft
    stmt = select(model).where(model.user_id == int(user_id))
    if tool:
        stmt = stmt.where(model.tool == tool)
    if conversation_id:
        stmt = stmt.where(model.conversation_id == conversation_id)
    stmt = stmt.where(_project_condition(model, project_id))
    row = (await db.execute(stmt.order_by(model.updated_at.desc()))).scalars().first()
    if row is None:
        return None
    if datetime.now() - row.updated_at > _PENDING_TTL:
        await db.delete(row)
        await db.commit()
        return None
    try:
        args = json.loads(row.args_json or "{}")
    except (TypeError, ValueError):
        args = {}
    try:
        missing = json.loads(row.missing_json or "[]")
    except (TypeError, ValueError):
        missing = []
    context = args.pop("_context", {}) if isinstance(args, dict) else {}
    if not isinstance(context, dict):
        context = {}
    return row.tool, {
        "args": args if isinstance(args, dict) else {},
        "missing": missing if isinstance(missing, list) else [],
        "facts": context.get("facts") if isinstance(context.get("facts"), list) else [],
        "version": int(context.get("version") or 1),
        "last_message": str(context.get("last_message") or ""),
        "messages": context.get("messages") if isinstance(context.get("messages"), list) else [],
    }


async def clear_pending(db: AsyncSession, user_id: Any, tool: str | None = None,
                        conversation_id: str | None = None,
                        *,
                        project_id: int | None = None) -> None:

    if not user_id:
        return
    models = [AgentConversationDraft] if conversation_id else [AgentConversationDraft, AgentDraft]
    deleted = False
    for model in models:
        stmt = select(model).where(model.user_id == int(user_id))
        if tool:
            stmt = stmt.where(model.tool == tool)
        if conversation_id:
            stmt = stmt.where(model.conversation_id == conversation_id)
        stmt = stmt.where(_project_condition(model, project_id))
        for row in (await db.execute(stmt)).scalars().all():
            await db.delete(row)
            deleted = True
    if deleted:
        await db.commit()



_TOOL_LABELS = {
    "create_work_record": "工作记录",
    "create_hazard": "安全隐患",
    "create_hazard_rectification_doc": "隐患整改通知",
    "create_provform_doc": "省统表文书",
    "generate_document": "文书",
    "undo_last_action": "撤销操作",
}


def tool_label(tool: str) -> str:
    return _TOOL_LABELS.get(tool, tool)


def _draft_form_code(tool: str, args: dict) -> str | None:

    if tool == "create_hazard":
        return "gdaq_30308_yinhuan"
    if tool == "create_work_record":
        record_type = str(args.get("record_type") or "").strip()
        if not record_type:
            return None
        is_weida = bool(args.get("is_weida")) or record_type == "危大"
        return record_field_spec.form_for_record_type(record_type, is_weida)
    return None


async def list_pending(db: AsyncSession, user_id: Any,
                       conversation_id: str | None = None,
                       *,
                       project_id: int | None = None) -> list[dict]:

    if not user_id:
        return []
    models = [AgentConversationDraft] if conversation_id else [AgentConversationDraft, AgentDraft]
    rows = []
    for model in models:
        stmt = select(model).where(model.user_id == int(user_id))
        if conversation_id:
            stmt = stmt.where(model.conversation_id == conversation_id)
        stmt = stmt.where(_project_condition(model, project_id))
        rows.extend((model, row) for row in (await db.execute(
            stmt.order_by(model.updated_at.desc())
        )).scalars().all())
    out: list[dict] = []
    now = datetime.now()
    expired: list[tuple[type, int]] = []
    for model, row in rows:
        if now - row.updated_at > _PENDING_TTL:
            expired.append((model, row.id))
            continue
        try:
            args = json.loads(row.args_json or "{}")
        except (TypeError, ValueError):
            args = {}
        try:
            missing = json.loads(row.missing_json or "[]")
        except (TypeError, ValueError):
            missing = []
        context = args.pop("_context", {}) if isinstance(args, dict) else {}
        if not isinstance(context, dict):
            context = {}
        out.append({
            "id": row.id,
            "conversation_id": getattr(row, "conversation_id", None),
            "tool": row.tool,
            "label": tool_label(row.tool),
            "form_code": _draft_form_code(row.tool, args if isinstance(args, dict) else {}),
            "args": args if isinstance(args, dict) else {},
            "missing": missing if isinstance(missing, list) else [],
            "facts": context.get("facts") if isinstance(context.get("facts"), list) else [],
            "version": int(context.get("version") or 1),
            "messages": context.get("messages") if isinstance(context.get("messages"), list) else [],
            "updated_at": row.updated_at.isoformat(),
        })
    if expired:
        for model, rid in expired:
            obj = await db.get(model, rid)
            if obj:
                await db.delete(obj)
        await db.commit()
    return out






async def _attachment_row(ctx: ToolContext, args: dict):
    from app.services import agent_attachment_service as attachments

    raw = args.get("id")
    if raw in (None, "") and len(ctx.attachment_ids or []) == 1:
        raw = ctx.attachment_ids[0]
    try:
        attachment_id = int(raw)
    except (TypeError, ValueError):
        return None, _ok("请给出附件编号（id）。")
    row = await attachments.get_attachment(
        ctx.db, attachment_id, user_id=int(ctx.user.id),
        project_id=ctx.project_id, conversation_id=ctx.conversation_id or "",
    )
    if row is None:
        available = [int(value) for value in (ctx.attachment_ids or [])]
        if available:
            return None, _ok(
                f"附件 id={attachment_id} 不在当前会话。当前可用附件 id={available}；"
                "请使用句柄里的 id，不要把第 1/2 个附件当成 id=1/2。"
            )
        return None, _ok("当前会话没有附件句柄；请让用户先上传附件。")
    return row, None


async def _attachment_describe(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    # 旧链路首步只会选 attachment_describe；直接读出内容并格式化成可读文本，
    # 不再把原始 JSON/句柄当最终回复。
    if row is not None:
        try:
            if row.ext in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}:
                viewed = await attachments.view_image(row)
                watermark = viewed.get("watermark") or {}
                fields = watermark.get("fields") or {}
                labels = [
                    ("project_name", "项目"),
                    ("section", "施工区域"),
                    ("inspector", "检查人"),
                    ("taken_at", "拍摄时间"),
                    ("location", "地点"),
                ]
                parts = [
                    f"{label}：{fields[key]}"
                    for key, label in labels
                    if str(fields.get(key) or "").strip()
                ]
                if not parts:
                    parts = ["未识别到有效水印字段"]
                observation = str(viewed.get("observation") or "").strip()
                text = f"【图片】{row.filename}\n水印：{'；'.join(parts)}"
                if observation:
                    text += f"\n画面观察：{observation}"
            else:
                read = await attachments.read_text(row, limit=4000)
                content = str(read.get("text") or "").strip()
                text = f"【文件】{row.filename}\n{content}" if content else ""
            if text.strip():
                return _ok(text, data={"id": row.id, "meta": row.meta_json})
        except Exception:
            pass

    return _ok(attachments.handle_text(row), data={"id": row.id, "meta": row.meta_json})


async def _attachment_read_text(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    result = await attachments.read_text(
        row, offset=int(args.get("offset") or 0), limit=min(int(args.get("limit") or 4000), 12000),
    )
    return _ok(
        f"【{row.filename}｜字符 {result['offset']}-{result['offset'] + len(result['text'])}/"
        f"{result['total_chars']}】\n{result['text']}" + ("\n（后面还有内容）" if result["truncated"] else ""),
        data=result,
    )


async def _attachment_read_table(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    try:
        result = await attachments.read_table(
            row, sheet=str(args.get("sheet") or ""),
            start_row=int(args.get("start_row") or 1),
            end_row=int(args.get("end_row") or 40),
        )
    except ValueError as exc:
        return _ok(str(exc))
    return _ok(
        f"【{row.filename}｜工作表 {result['sheet']}｜第 {result['start_row']}-{result['end_row']} 行】\n"
        + json.dumps(result, ensure_ascii=False, default=str),
        data=result,
    )


async def _attachment_view_image(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    try:
        result = await attachments.view_image(row)
    except ValueError as exc:
        return _ok(str(exc))
    return _ok(
        f"【{row.filename}｜水印】\n{json.dumps(result.get('watermark') or {}, ensure_ascii=False)[:1500]}\n"
        f"【画面观察】\n{result.get('observation') or '无'}",
        data=result,
    )


async def _attachment_search(ctx: ToolContext, args: dict) -> dict:
    row, error = await _attachment_row(ctx, args)
    if error:
        return error
    from app.services import agent_attachment_service as attachments

    result = await attachments.search(row, str(args.get("query") or ""), limit=8)
    return _ok(
        f"【{row.filename}｜检索“{result['query']}”】\n"
        + ("\n---\n".join(result["hits"]) if result["hits"] else "没有命中"),
        data=result,
    )


async def _ask_user(ctx: ToolContext, args: dict) -> dict:
    question = str(args.get("question") or "").strip()
    return _ok(question or "请再说得具体一点。", ask_user=True)


async def _final(ctx: ToolContext, args: dict) -> dict:
    text = str(args.get("text") or "").strip()
    return _ok(text or "好的。", final=True)


async def _record_type_catalog(ctx: ToolContext, args: dict) -> dict:
    """只读记录类型/表单目录；类型来自数据，模型按需查询。"""
    from app.services import agent_request_plan, record_field_spec

    items: list[dict[str, object]] = []
    for name in agent_request_plan.RECORD_TYPES:
        form = record_field_spec.form_for_record_type(name) or ""
        fields = [
            str(field.get("label") or field.get("canonical") or "")
            for field in record_field_spec.fields_of(form)
            if isinstance(field, dict)
        ][:20]
        items.append({"record_type": name, "form": form, "fields": fields})
    return _ok(
        "可用记录类型：" + "、".join(item["record_type"] for item in items),
        data={"items": items},
    )


async def _record_field_template(ctx: ToolContext, args: dict) -> dict:
    """按记录类型返回字段模板（key/canonical/label/required/kind），供模型逐项填写。"""
    from app.services import form_routing

    record_type = _norm_record_type(str(args.get("record_type") or ""))
    if record_type == "待定":
        return _ok("先确定记录类型，再查字段模板。", data={"record_type": record_type, "fields": []})
    form = form_routing.default_record_form(record_type, ctx.project) or ""
    items: list[dict[str, object]] = []
    for field in record_field_spec.fields_of(form):
        if not isinstance(field, dict):
            continue
        canonical = str(field.get("canonical") or "")
        key = str(field.get("key") or canonical)
        if not (canonical or key):
            continue
        arg = field.get("arg")
        options = record_field_spec.ENUM_OPTIONS.get(str(arg or canonical or key)) or []
        items.append({
            "key": key,
            "canonical": canonical,
            "label": str(field.get("label") or ""),
            "required": bool(field.get("required")),
            "kind": str(field.get("kind") or ""),
            "section": str(field.get("section") or ""),
            "options": list(options),
        })
    required_ask = [
        item["label"] for item in items
        if item["required"] and item["kind"] != "auto"
    ]
    auto_labels = [item["label"] for item in items if item["kind"] == "auto"]
    field_desc = "；".join(
        f"{item['canonical'] or item['key']}={item['label']}" for item in items[:30]
    )
    return _ok(
        f"{record_type}字段模板（{form}）共 {len(items)} 项。"
        "需要从材料填的必填项：" + ("、".join(required_ask[:12]) or "无")
        + "。系统自动字段（不要向用户追问）：" + ("、".join(auto_labels[:8]) or "无")
        + "。字段：" + field_desc,
        data={
            "record_type": record_type, "form": form, "fields": items,
            "auto_fields": [item for item in items if item["kind"] == "auto"],
            "required_ask": [item for item in items if item["required"] and item["kind"] != "auto"],
        },
    )


async def _proposal_create_work_records(ctx: ToolContext, args: dict) -> dict:
    """把模型读出来的多条候选落成待确认整理计划；不直接写工作记录。"""
    from app.models.agent_draft import AgentReviewPlan
    from app.services import agent_review_plan

    raw = args.get("candidates")
    if not isinstance(raw, list) or not raw:
        return _ok("没有可整理的候选记录。")
    events: list[dict[str, Any]] = []
    evidence_entries: list[dict[str, Any]] = []
    for index, item in enumerate(raw[:50], 1):
        if not isinstance(item, dict):
            continue
        record_type = _norm_record_type(str(item.get("record_type") or "待定"))
        content = str(item.get("content") or item.get("work_content") or "").strip()
        date_value = str(item.get("date") or item.get("record_date") or "").strip()
        section = str(item.get("section") or "").strip()
        location = str(item.get("location") or "").strip()
        if not (content or section or location):
            continue
        evidence_ids: list[str] = []
        if ctx.attachment_ids:
            sources = item.get("sources")
            if not isinstance(sources, list) or not sources:
                return _invalid("MISSING_SOURCE", "有附件时每条候选必须提供 sources（本轮读过的附件）")
            read_ids = getattr(ctx, "read_attachment_ids", set())
            for source in sources:
                if not isinstance(source, dict):
                    return _invalid("INVALID_SOURCE", "sources 项必须是对象")
                try:
                    source_id = int(source.get("attachment_id") or 0)
                except (TypeError, ValueError):
                    return _invalid("INVALID_SOURCE", "sources.attachment_id 必须是整数")
                if source_id not in read_ids:
                    return _invalid("INVALID_SOURCE", f"附件 {source_id} 本轮未被读取；先读取再提案")
                entry = {
                    "id": f"ev{len(evidence_entries) + 1}",
                    "attachment_id": source_id,
                    "source_type": "attachment",
                }
                locator = source.get("locator")
                if isinstance(locator, dict) and locator:
                    entry["locator"] = locator
                evidence_entries.append(entry)
                evidence_ids.append(entry["id"])
        events.append({
            "id": f"e{index}",
            "title": (content or section or record_type)[:80],
            "location": location,
            "section": section,
            "content": content,
            "date": date_value,
            "date_confirmed": bool(date_value),
            "date_source": str(item.get("date_source") or "agent"),
            "evidence_ids": evidence_ids,
            "forms": [],
            "record_type": record_type,
            "record_type_confirmed": record_type != "待定",
            "record_type_confidence": 0.9 if record_type != "待定" else 0.4,
            "fields": {},
            "entity_fields": {
                "section": section,
                "location": location,
                "content": content,
                "problems": str(item.get("problems") or ""),
                "treatment": str(item.get("treatment") or ""),
            },
            "import_simple": True,
            "item_status": "ready" if record_type != "待定" else "needs_type",
            "unresolved_conflicts": [],
        })
    if not events:
        return _ok("候选里没有可用的工作内容。")
    plan = {
        "schema_version": 1,
        "request_text": str(ctx.message or "从附件整理工作记录"),
        "evidence": evidence_entries,
        "events": events,
        "unassigned_ids": [],
        "form_contracts": {},
    }
    try:
        agent_review_plan.validate_plan(plan)
    except ValueError as exc:
        return _ok(f"整理计划校验失败：{exc}")
    conversation_id = str(ctx.conversation_id or "")
    existing = (await ctx.db.execute(select(AgentReviewPlan).where(
        AgentReviewPlan.user_id == int(ctx.user.id),
        AgentReviewPlan.project_id == ctx.project_id,
        AgentReviewPlan.conversation_id == conversation_id,
    ))).scalars().first()
    if existing and existing.status != "executed":
        existing.revision += 1
        existing.status = "draft"
        existing.plan_json = json.dumps(plan, ensure_ascii=False)
        existing.confirmed_revision = None
        existing.executed_revision = None
        existing.execution_result_json = None
        existing.updated_at = datetime.now()
        row = existing
    elif existing:
        existing.revision += 1
        existing.status = "draft"
        existing.plan_json = json.dumps(plan, ensure_ascii=False)
        existing.confirmed_revision = None
        existing.executed_revision = None
        existing.execution_result_json = None
        existing.updated_at = datetime.now()
        row = existing
    else:
        row = AgentReviewPlan(
            user_id=int(ctx.user.id), project_id=ctx.project_id,
            conversation_id=conversation_id, revision=1, status="draft",
            plan_json=json.dumps(plan, ensure_ascii=False),
        )
        ctx.db.add(row)
    await ctx.db.flush()
    payload = {
        "id": row.id, "conversation_id": conversation_id, "revision": row.revision,
        "status": row.status, "confirmed_revision": None, "executed_revision": None,
        "execution_result": None, "plan": plan,
        "issues": agent_review_plan.review_issues(plan),
    }
    return _ok(
        f"已整理 {len(events)} 条候选，请核对后确认。",
        review_plan=payload,
    )


async def _proposal_create_hazard(ctx: ToolContext, args: dict) -> dict:
    from app.models.agent_proposal import AgentProposal

    description = str(args.get("description") or "").strip()
    if not description:
        return _ok("缺少隐患描述。")
    attachment_ids = [
        int(value) for value in (args.get("attachment_ids") or [])
        if str(value).isdigit() and int(value) in getattr(ctx, "read_attachment_ids", set())
    ]
    if not attachment_ids:
        # 模型漏填/本轮没重读时，用会话附件里的图片兜底，保证隐患有取证影像。
        from sqlalchemy import select

        from app.models.agent_attachment import AgentAttachment

        candidates = set(getattr(ctx, "attachment_ids", []) or [])
        if candidates:
            rows = (await ctx.db.execute(
                select(AgentAttachment).where(AgentAttachment.id.in_(candidates))
            )).scalars().all()
            attachment_ids = [
                int(row.id) for row in rows
                if str(getattr(row, "filename", "")).lower().endswith(
                    (".jpg", ".jpeg", ".png", ".webp", ".heic")
                )
            ][:3]
    row = AgentProposal(
        user_id=int(ctx.user.id), project_id=ctx.project_id,
        conversation_id=str(ctx.conversation_id or ""), request_id="",
        kind="hazard", status="draft",
        payload_json={
            "description": description,
            "section": str(args.get("section") or ""),
            "location": str(args.get("location") or ""),
            "attachment_ids": attachment_ids,
        },
    )
    ctx.db.add(row)
    await ctx.db.flush()
    return _ok(
        f"发现隐患候选：{description}。确认后才会创建隐患记录。",
        proposal={"id": row.id, "kind": "hazard", "payload": row.payload_json},
    )


async def _skill_load(ctx: ToolContext, args: dict) -> dict:
    from app.services import agent_skills

    try:
        skill = agent_skills.load_skill(str(args.get("name") or ""))
    except ValueError as exc:
        return _ok(f"技能读取失败：{exc}")
    return _ok(
        f"【技能 {skill['name']}】\n{skill['body']}",
        data={"skill": skill["name"], "description": skill["description"]},
    )


async def _skill_read(ctx: ToolContext, args: dict) -> dict:
    from app.services import agent_skills

    try:
        body = agent_skills.read_resource(
            str(args.get("name") or ""), str(args.get("path") or ""),
        )
    except ValueError as exc:
        return _ok(f"技能引用读取失败：{exc}")
    return _ok(body[:12000], data={"path": str(args.get("path") or "")})


async def _session_search(ctx: ToolContext, args: dict) -> dict:

    from app.services import agent_session_events as _session_events

    conversation_id = (ctx.conversation_id or "").strip()
    if not conversation_id:
        return _ok("这次对话还没有可回读的会话记录。")
    events = await _session_events.load_events(
        ctx.db, user_id=int(ctx.user.id), project_id=ctx.project_id,
        conversation_id=conversation_id,
    )
    hits = _session_events.search_events(events, str(args.get("query") or ""), limit=8)
    if not hits:
        return _ok("本次会话里没找到相关内容；我不会去别的会话里翻。")
    lines = [f"seq {item['seq']}｜{item['type']}｜来源={item['source']}：{item['text']}"
             for item in hits]
    return _ok("本次会话里找到这些记录：\n" + "\n".join(lines), data={"hits": hits})


async def _session_get(ctx: ToolContext, args: dict) -> dict:

    from app.services import agent_session_events as _session_events

    conversation_id = (ctx.conversation_id or "").strip()
    if not conversation_id:
        return _ok("这次对话还没有可回读的会话记录。")
    try:
        seq = int(args.get("seq"))
    except (TypeError, ValueError):
        return _ok("请给出要查看的记录序号（seq）。")
    events = await _session_events.load_events(
        ctx.db, user_id=int(ctx.user.id), project_id=ctx.project_id,
        conversation_id=conversation_id,
    )
    item = next((event for event in events if event.seq == seq), None)
    if item is None:
        return _ok("本次会话里没有这个序号的记录。")
    return _ok(
        f"seq {item.seq}｜{item.type}｜来源={item.source_kind}："
        + json.dumps(item.data_json, ensure_ascii=False)[:1600],
    )


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "ask_user",
        "信息不足或需要用户确认时，向用户问一个最关键的问题；不要连续追问多个字段。",
        {"*question": "问题", "options": "可选选项，用 / 分隔"},
        None, "read", _ask_user,
        ("你想记成巡视还是旁站？",),
    ),
    ToolSpec(
        "final",
        "本轮不需要写操作时，用这句话给用户最终答复。",
        {"*text": "答复正文"},
        None, "read", _final,
        ("已看完附件，没有需要入库的记录。",),
    ),
    ToolSpec(
        "record_type_catalog",
        "查询监理记录类型与表单字段目录；不确定 record_type 时先调用，不要猜。",
        {},
        None, "read", _record_type_catalog,
        ("有哪些记录类型",),
        concurrency_safe=True,
        output_schema={
            "type": "object",
            "required": ["ok", "reply"],
            "properties": {"ok": {"type": "boolean"}, "reply": {"type": "string"}},
        },
    ),
    ToolSpec(
        "record_field_template",
        "查询系统内置记录字段模板（旧模板，key/canonical/label/required）。"
        "仅用于其自身表单；监理统表/必填字段/填格坐标请用 template_get，不要用它回答统表字段。",
        {"*record_type": "记录类型，例如 验收/旁站/巡视/见证"},
        None, "read", _record_field_template,
        ("验收记录要填哪些字段",),
        concurrency_safe=True,
        output_schema={
            "type": "object",
            "required": ["ok", "reply"],
            "properties": {"ok": {"type": "boolean"}, "reply": {"type": "string"}},
        },
    ),
    ToolSpec(
        "proposal_create_work_records",
        "把已经读到的多条工作内容整理成待确认计划；只能提案，不能直接写库。每条候选必须有 record_type/date/section/content 中的内容。",
        {},
        "work_record", "write", _proposal_create_work_records,
        ("把这份日报整理成工作记录",),
        input_schema={
            "type": "object",
            "properties": {
                "candidates": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "record_type": {"type": "string", "description": "记录类型；不确定时先调用 record_type_catalog"},
                            "date": {"type": "string", "description": "YYYY-MM-DD"},
                            "section": {"type": "string"},
                            "location": {"type": "string"},
                            "content": {"type": "string"},
                            "problems": {"type": "string"},
                            "treatment": {"type": "string"},
                            "fields": {
                                "type": "object",
                                "additionalProperties": {"type": "string"},
                                "description": "按 record_field_template 的 key/canonical 填写；材料里读到的原文，不要编造",
                            },
                            "sources": {
                                "type": "array",
                                "description": "本轮读过的附件及定位；有附件时必填",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "attachment_id": {"type": "integer"},
                                        "locator": {"type": "object"},
                                    },
                                    "required": ["attachment_id"],
                                },
                            },
                        },
                        "required": ["record_type", "content"],
                    },
                }
            },
            "required": ["candidates"],
        },
    ),
    ToolSpec(
        "proposal_create_hazard",
        "把已经确认存在风险的现场情况整理成隐患提案；只能提案，不能直接写库。",
        {"*description": "隐患描述", "section": "部位", "location": "地点",
         "attachment_ids": {"type": "array", "items": {"type": "integer"},
                            "description": "本次隐患取证所用照片附件 id（必须是本轮读过的）"}},
        "hazard_ai", "write", _proposal_create_hazard,
        ("这个边坡没有支护，记一条隐患",),
    ),
    ToolSpec(
        "attachment_describe",
        "查看当前会话附件的基本信息（文件名、大小、摘要、sheet/页数等）。用户上传了文件或你不确定格式时先调它。",
        {"*id": "附件编号（用句柄里的 id=...，不要问用户）"},
        None, "read", _attachment_describe,
        ("看看这个附件",),
    ),
    ToolSpec(
        "attachment_read_text",
        "分段读取当前会话附件的文字（PDF/docx/xlsx/txt）。不要一次吞全篇，按 offset/limit 分段读。",
        {"*id": "附件编号（用句柄里的 id=...，不要问用户）", "offset": "起始字符（默认 0）", "limit": "最多字符数（默认 4000）"},
        None, "read", _attachment_read_text,
        ("读一下这份 PDF 前 4000 字",),
    ),
    ToolSpec(
        "attachment_read_table",
        "按工作表读取 xlsx 的原始单元格和坐标/合并区。不要假设第一行是表头或一行一条记录；按实际内容判断。",
        {"*id": "附件编号（用句柄里的 id=...，不要问用户）", "sheet": "工作表名（可选）", "start_row": "起始行（默认 1）", "end_row": "结束行（默认 40）"},
        None, "read", _attachment_read_table,
        ("看看这个表第 1 到 40 行",),
    ),
    ToolSpec(
        "attachment_view_image",
        "查看当前会话的图片附件：返回水印 OCR 与画面观察。只有用户明确要求看图片/判断现场时才调用。",
        {"*id": "附件编号（用句柄里的 id=...，不要问用户）", "detail": "观察粒度：auto/high（可选）"},
        None, "read", _attachment_view_image,
        ("看看这张照片拍的是什么",),
    ),
    ToolSpec(
        "attachment_search",
        "在当前会话附件里按关键词定位片段（带上下文），适合先找再细读。",
        {"*id": "附件编号（用句柄里的 id=...，不要问用户）", "*query": "关键词"},
        None, "read", _attachment_search,
        ("找一下附件里的明天计划",),
    ),
    ToolSpec(
        "session_search",
        "回读当前会话里说过的原话和上下文（只查本次会话，不跨会话）。用户说「刚才那条」「前面说的」「我上次填的」时用。",
        {"*query": "要找的关键词", "limit": "最多返回条数（可选）"},
        None, "read", _session_search,
        ("刚才那条巡视的部位是什么",),
    ),
    ToolSpec(
        "session_get",
        "按序号精确回读当前会话的一条记录。只查本次会话。",
        {"*seq": "会话事件序号（session_search 返回的 seq）"},
        None, "read", _session_get,
        ("查看会话里第 12 条记录",),
    ),
    ToolSpec(
        "create_work_record",
        "新建工作记录或平行检验记录（巡视/旁站/验收/见证/平行检验/起重机械安拆检查/待定）。用户描述现场情况、要求「记录一下/记一条」时用。"
        "record_type 必须优先使用用户明确说出的类型；图片/水印素材本身不能推断记录类型，类型不明时先澄清。",
        {"record_type": "记录类型：巡视/旁站/验收/见证/平行检验/起重机械安拆检查（用户未明确时必须先追问，不能因有图片默认巡视）",
         "*work_content": "施工内容或现场情况",
         "section": "施工区域，如 3号楼二层", "location": "具体位置", "weather": "天气",
         "problems": "巡视的「问题及处理情况」，**必填、严禁留空**。用户原话说了问题/符合要求就原样传入；用户没说时，必须从各张照片素材的【图片内容观察】里归结：任一张看出问题→按「图N：…问题…，已要求整改」汇总；全部照片都看不出问题→填「经巡视，各部位未发现质量、安全问题（符合要求）」。绝不许因为用户没说就空着，也绝不许没依据硬写「符合要求」。",
         "treatment": "处理意见及措施", "worker_count": "施工人数（整数）",
         "record_date": "业务日期 YYYY-MM-DD（默认今天）",
         "inspection_start_time": "巡视开始时间 HH:MM（巡视记录，如 9:00）",
         "inspection_end_time": "巡视结束时间 HH:MM（巡视记录，如 11:00；用户给时间段也可只填 inspection_time）",
         "inspection_time": "巡视时间段原文（如「9:00 到 17:30」）；中文时间如「九点到五点半」也原样传入，服务端会换算",
         "station_process": "旁站关键工序（旁站记录）",
         "station_part": "旁站关键部位/施工部位（旁站记录，如 西楼A区十层墙柱、十一层梁板）",
         "station_content": "旁站的关键部位、关键工序施工情况原文（人员/机械/材料/方量等，保留用户原话要点）",
         "station_conclusion": "旁站结论：用户说「符合要求/无异常」时必须原样传入（旁站记录）",
         "station_start_time": "旁站开始时间 HH:MM", "station_end_time": "旁站结束时间 HH:MM",
         "acceptance_result": "验收结果：合格/不合格/待整改（验收记录）",
         "acceptance_participants": "参验单位及人员（验收记录）", "acceptance_basis": "检验依据（验收记录）",
         "witness_material_name": "材料名称（见证记录）：名称与规格分开填，这里只填名称本身，如「钢筋」",
         "witness_material_spec": "规格型号（见证记录）：型号/牌号/直径/等级，如「HRB400 Φ25」；用户说了就拆出来单独填，别并进材料名",
         "witness_quantity": "取样数量（见证记录）", "witness_unit": "计量单位（见证记录）",
         "witness_cert_no": "合格证/检测报告编号（见证记录）",
         "hazard_type": "危大工程名称/类型（危大巡视，如「落地式钢管脚手架工程-一般危大工程」；含类型名会据此带出检查表）",
         "wind": "风力（危大巡视表，如 无风/微风/和风）",
         "subcontract_unit": "专业分包单位（危大巡视表）",
         "extra_fields": "字段表栏目（对象，键=字段 key 如 1_13、10_14；上面没单列参数的栏目都放这里，值填用户原话）",
         "image_groups": "多类照片分组（列表，仅当这批照片确实跨多种记录类型才传）：每项 {record_type: 巡视/旁站/验收/见证/平行检验/待定, image_indices: [图在消息里的 1-based 序号]}；单一类型多图不要传（直接建一条、多图挂同一条）。确认轮不必重传，系统已记住分组。"},
        "work_record", "write", _create_work_record,
        ("3号楼二层临边防护，9:00 到 11:00，符合要求，记一条巡视",
         "记一条旁站：屋面防水卷材铺贴，9:00 到 12:00，10人"),
    ),
    ToolSpec(
        "create_hazard",
        "新建隐患记录（文字描述即可，含风险类别/主要风险/证据/复查建议）。",
        {"*description": "现场情况描述", "section": "施工区域", "location": "具体位置"},
        "hazard_ai", "write", _create_hazard,
        ("楼面积水还有碎石，有滑倒风险",),
    ),
    ToolSpec(
        "create_hazard_rectification_doc",
        "从当前项目已有的隐患主记录生成并关联 GDAQ30308 安全隐患整改通知；绝不能独立创建孤立通知单。",
        {"*hazard_id": "当前项目的隐患记录编号", "deadline": "整改期限 YYYY-MM-DD（可省略）"},
        "hazard_ai", "write", _create_hazard_rectification_doc,
        ("给隐患 123 生成安全整改通知",),
    ),
    ToolSpec(
        "create_hazard_reply_doc",
        "从已有隐患整改提交生成 GDAQ20309 整改回复单；必须已有整改通知和真实整改影像/完成时间。",
        {"*hazard_id": "当前项目的隐患记录编号", "rectify_desc": "整改完成情况（可省略，按真实整改记录生成）", "rechecker": "实际复查人（只有已完成复查时填写）"},
        "hazard_ai", "write", _create_hazard_reply_doc,
        ("给隐患 123 生成整改回复单",),
    ),
    ToolSpec(
        "recheck_hazard",
        "对已提交整改影像的隐患执行复查；必须处于待复查状态，结果合格才闭环。",
        {"*hazard_id": "当前项目的隐患记录编号", "*passed": "是否合格 true/false", "remark": "复查意见"},
        "hazard_ai", "write", _recheck_hazard,
        ("复查隐患 123，合格",),
    ),
    ToolSpec(
        "dispatch_task",
        "派单：把一项任务指派给本项目的监理人员（总监/总代口述即可）。"
        "用户说「让某某去…」「派某某…」「给某某派个单/任务」时用。"
        "被指派人必须是本项目持 task_receive 岗位的有效成员，说姓名即可（或 user id）。"
        "类别默认「其他事务」，用户说了类别词（巡视检查/验收管理/见证取样/旁站监督/隐患处理/文书处理/整改跟踪）时映射。"
        "优先级默认「中」。派单成功会通知对方（眼镜端+微信）。",
        {"*title": "任务标题（用户口述的任务内容，动词开头，如「检查3号楼二层临边防护」）",
         "*assignee_name": "被指派人姓名（本项目成员名，用户原话里的名字）",
         "assignee_id": "被指派人 user id（知道 id 时优先）",
         "description": "任务描述/要求细节",
         "category": "类别：巡视检查/验收管理/见证取样/旁站监督/隐患处理/文书处理/整改跟踪/其他事务",
         "priority": "优先级：低/中/高/紧急"},
        "task_assign", "write", _dispatch_task,
        ("让张三去检查3号楼二层的临边防护", "给李四派个单：复查昨天那条隐患的整改情况"),
    ),
    ToolSpec(
        "create_provform_doc",


        f"凭空新建一张省统表空表，内容由用户**当场口述**的字段决定"
        f"（{'、'.join(n for _c, n in PROVFORM_CHOICES)}）。"
        "🔴 与 generate_document 的分工：本工具用于「没有现成记录/时间范围可依据、"
        "要从零口述填一张表」的场景（如「建一份监理工程师通知单：要求整改脚手架搭设」）；"
        "若用户指代**某条已有记录**（「把这条记录…」）或给了**时间范围**（「今天的/本月」），"
        "应改用 generate_document（它从工作记录或按日/周/月聚合取数，不用用户口述）。"
        "🔴 日期/星期/天气由系统自动预填（日期取今天、星期随之推算、天气按项目坐标联网取实况，"
        "取不到则留空），**不要因为缺这几项就追问用户**；用户若主动说了日期或天气则以其为准。"
        "所以像安全监理日志这类表，只需向用户收齐施工内容、安全检查情况、处理措施、"
        "隐患整改情况、危大工程状况等**业务栏目**即可。"
        "安全隐患整改通知 GDAQ30308 必须通过 create_hazard_rectification_doc 从隐患主记录生成。",
        {"*form_code": f"表式代码或表名，如 gd_b_215_tongzhi 或「监理工程师通知单」"
                       f"（可选：{'、'.join(n for _c, n in PROVFORM_CHOICES)}）",
         "fields": "字段对象，键用表式字段 key（如 1_01/1_15）", "title": "文书标题（可省略）"},
        "work_record", "write", _create_provform_doc,
        ("建一份监理工程师通知单：要求整改脚手架搭设",),
    ),
    ToolSpec(
        "generate_document",
        "生成监理文书，有两条互斥路径，按用户指的是「某一条记录」还是「一段时间」来选："
        "①用户指代**某条具体记录**（「这条记录」「刚才那条」「上面那单」，通常前文刚建过记录、"
        "话里带得到它的 ID）→ 只传 record_id，把那条记录渲染成对应的省统表；"
        "③用户给的是**时间范围**（「今天的」「本周」「本月」「10月的」）→ 只传 period（+可选 date），"
        "按日/周/月聚合当天/当周/当月的全部记录成监理日志、周报或月报。"
        "🔴 判据是「有没有指代到单条记录」，不是文书名叫什么：「把这条记录生成监理日志」走①传 record_id；"
        "「生成今天的监理日志」走③传 period=day。两者不要同时传。"
        "🔴 **监理日志 vs 监理日记**：用户说「监理日记 / 我的日记 / 个人日记」= 个人维度，"
        "period=day 且 form_code=jianli_riji（只聚合该用户当天自己的记录，落款本人）；"
        "说「监理日志」= 项目维度，不带 form_code。两者不要混。"
        "🔴 路径③里「安全监理日志」是**独立表式**（form_code=anquan_jianli_rizhi），"
        "不要退化成普通监理日志：用户说「生成今天的安全监理日志 / 安全日志」时，"
        "period=day 且必须同时传 form_code（表名或 code 都可，服务端会归一）。"
        "🔴 extra_fields 只放**系统取不到、用户当场补充**的字段（如上级/质监站检查情况、"
        "停水停电等其他有关事项）；日期/星期/天气/记录内容由聚合自动取，**不要**塞进 extra_fields，"
        "更不要因为缺这些就去追问用户。",
        {"record_id": "路径①：工作记录 id（用户指代某条记录时必填，从前文里取出那个 ID）",
         "form_code": "指定表式代码或表名（可省略，默认按记录类型/周期选表）；"
                      "路径②生成「安全监理日志」时必填 anquan_jianli_rizhi",
         "period": "路径②：聚合周期 day/week/month 或 日/周/月（用户给时间范围时用）",
         "date": "路径②：聚合基准日期 YYYY-MM-DD（可省略，默认今天）",
         "extra_fields": "路径②可选：用户当场补充、系统取不到的字段，键用表字段 key 或 canonical"
                         "（如 7_12 上级/质监站检查情况、7_13 其他有关事项、weather 天气）"},
        "work_record", "write", _generate_document,
        ("把这条记录生成监理日志", "生成今天的监理日志", "生成本月监理月报",
         "生成今天的安全监理日志"),
    ),
    ToolSpec(
        "undo_last_action",
        "撤销最近一次由聊天新建的记录/隐患/文书（24 小时内）。用户说「撤销」「删掉刚才那条」「说错了」时用。",
        {},
        None, "destructive", _undo_last_action,
        ("撤销", "刚才那条删掉"),
    ),
    ToolSpec(
        "query_work_records",
        "查询工作记录列表（可按区域/类型/关键词筛选，也可问「今天记了几条」）。",
        {"section": "施工区域关键词", "record_type": "记录类型", "keyword": "内容关键词"},
        None, "read", _query_work_records,
        ("我今天记了几条", "3号楼有哪些记录"),
    ),
    ToolSpec(
        "query_hazards",
        "查询隐患记录列表（可按状态/区域筛选，如「未整改的隐患」）。",
        {"status": "状态关键词，如 已提报/整改中/已闭环", "section": "施工区域关键词"},
        None, "read", _query_hazards,
        ("未整改的隐患有哪些",),
    ),
    ToolSpec(
        "query_documents",
        "查询监理文书列表（可按文书类型筛选，如「有没有监理月报」）。",
        {"doc_type": "文书类型关键词，如 监理月报/通知单", "keyword": "标题关键词"},
        None, "read", _query_documents,
        ("有没有监理月报",),
    ),
    ToolSpec(
        "knowledge_search",
        "在员工总结/报表等资料库中按语义检索历史和经验；问「以前怎么做的/有没有类似总结/资料库里怎么写的」时用。",
        {"*query": "检索关键词或一句话", "top_k": "可选，返回条数 1-10", "kb_id": "可选，限定资料库 id"},
        "knowledge_base", "read", _knowledge_search,
        ("资料库里以前安全巡检怎么做的", "搜一下员工总结里关于验收的经验"),
        concurrency_safe=True,
    ),
    ToolSpec(
        "knowledge_read",
        "读取 knowledge_search 命中的资料全文；需要看完整总结/报表而不是片段时用。",
        {"*source_id": "knowledge_search 返回的 source_id", "max_chars": "可选，最多读取字符数"},
        "knowledge_base", "read", _knowledge_read,
        ("读一下 employee_summary.md 全文",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "template_get",
        "按记录类型和工程类型取监理统表、填格坐标；整理记录前先确认用哪张表、有哪些必填格。",
        {"*record_type": "记录类型，如 旁站/巡视/监理日志", "project_type": "市政/房建，默认市政"},
        "work_record", "read", _kb_template_get,
        ("旁站记录用哪张表", "房建监理日志用哪张表"),
        concurrency_safe=True,
    ),
    ToolSpec(
        "rule_eval",
        "按记录类型/工程类型/工序求值知识库规则：生成触发、选表、分类路由。",
        {"*record_type": "记录类型", "project_type": "市政/房建", "process": "工序或施工内容"},
        "work_record", "read", _kb_rule_eval,
        ("水泥搅拌桩施工按什么记录", "深基坑开挖出哪张表"),
        concurrency_safe=True,
    ),
    ToolSpec(
        "validate_draft",
        "校验记录草稿：必填字段、表式、禁写内容、问题处理格式。生成正式记录前必须调用。",
        {"*record_type": "记录类型", "fields": "字段 JSON 对象", "text": "草稿正文",
         "project_type": "市政/房建"},
        "work_record", "read", _kb_validate_draft,
        ("校验这条旁站记录草稿",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "record_resolve",
        "根据材料/工序判断候选记录类型；不要强行归类，返回候选与依据。",
        {"*text": "材料摘要或工序描述"},
        "work_record", "read", _kb_record_resolve,
        ("水泥搅拌桩施工算什么记录", "深基坑开挖算什么记录"),
        concurrency_safe=True,
    ),
    ToolSpec(
        "process_path",
        "在记录分流/审批流程图里查找从某个起点出发的路径。",
        {"*start": "起点，如 工作台录入/记录/审批"},
        "work_record", "read", _kb_process_path,
        ("工作台录入之后怎么分流",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "knowledge_query",
        "按 kind 查询知识包：cases/fields/ontology/rules/templates；只读、简单过滤。",
        {"*kind": "cases/fields/ontology/rules/templates", "filters": "过滤 JSON 对象",
         "limit": "返回条数"},
        "work_record", "read", _kb_knowledge_query,
        ("查旁站记录字段", "查所有范本"),
        concurrency_safe=True,
    ),
    ToolSpec(
        "case_match",
        "按工序/记录类型匹配 19 类旁站范本，返回可参考的写法。",
        {"process": "工序", "record_type": "记录类型", "text": "材料摘要", "limit": "条数"},
        "work_record", "read", _kb_case_match,
        ("混凝土浇筑旁站范本",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "text_search",
        "在编译后的知识包文本中检索（案例/字段/规则/模板），返回 locator。",
        {"*query": "检索词", "limit": "条数"},
        "work_record", "read", _kb_text_search,
        ("搜索旁站范本",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "read_source",
        "按知识包 locator 回查对象（doc/line/sheet/row）。",
        {"doc": "文件名", "line": "行号", "sheet": "工作表", "row": "行号", "limit": "条数"},
        "work_record", "read", _kb_read_source,
        ("读每日资料生成规则第 97 行",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "approval_get",
        "查询知识包的审批对象：需审批/签认链/归档，返回节点 locator。",
        {"kind": "approval_required/signoff_chain/archive/...", "query": "关键词", "limit": "条数"},
        "work_record", "read", _kb_approval_get,
        ("哪些记录需要总监签认",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "table_query",
        "只读查询 xlsx 表格行：按 sheet + 关键词，返回行号/单元格/locator。",
        {"query": "关键词", "sheet": "工作表名", "limit": "行数"},
        "work_record", "read", _kb_table_query,
        ("查字段清单里的旁站行", "查验收要点"),
        concurrency_safe=True,
    ),
    ToolSpec(
        "approval_decide",
        "判断记录是否需要审批：无 applies_to 时返回 needs_review，不猜。",
        {"record_type": "记录类型", "project_type": "工程类型", "facts": "事实对象"},
        "work_record", "read", _kb_approval_decide,
        ("这条旁站记录要不要总监签认",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "read_spill",
        "读取被输出预算裁剪的完整工具结果片段（spill_id/offset/limit）。",
        {"*spill_id": "裁剪返回的 spill_id", "offset": "字符偏移", "limit": "字符数"},
        "work_record", "read", _read_spill,
        ("读取 spill 全文",),
        concurrency_safe=True,
    ),
    ToolSpec(
        "query_regulation",
        "检索规范依据（规范/标准/条文问答）。问「规范怎么要求」「依据是哪条」时用。",
        {"*keyword": "检索关键词", "question": "用户原始问法（可省略）"},
        None, "read", _query_regulation,
        ("模板支撑验收规范怎么要求",),
    ),
    ToolSpec(
        "review_plan_doc",
        "依据住建部「严重缺陷清单」（建办质〔2024〕63 号，80 条红线）审查危大工程专项施工方案，"
        "逐条对照给出通过/不通过与整改建议。用户说「审查方案/审方案/按80条/核对严重缺陷/查方案缺什么」"
        "且提供了方案正文时用。content 放方案全文（用户直接粘贴的文字，或已解析的文档内容）。",
        {"*content": "方案全文/正文（用户粘贴或文档已解析的文本）",
         "work_type": "工程类型（基坑/模板/起重/脚手架/拆除/暗挖/幕墙/人工挖孔桩/钢结构，可省略，服务端自动推断）"},
        "work_record", "read", _review_plan_doc,
        ("审查这份基坑专项施工方案", "帮我按严重缺陷清单查一下这个方案"),
    ),
    ToolSpec(
        "query_weather",
        "查询指定日期（默认今天）项目所在地天气。",
        {"date": "日期 YYYY-MM-DD（可省略）"},
        None, "read", _query_weather,
        ("今天天气怎么样",),
    ),
    ToolSpec(
        "navigate",
        "打开系统页面（工作记录/巡视记录/验收记录/旁站记录/见证记录/隐患/隐患识别/文书/监理文书/台账/规范查询/拍照识别/待办/看板/资料库/知识库/省统表录入/平行检验/我的）。"
        "用户说「打开XX」「查看XX」「XX页面」或只报一个页面名/功能名时用；不要追问用户想干什么，也不要当成知识问答。",
        {"*page": "页面名，如 工作记录/台账/规范查询"},
        None, "read", _navigate,
        ("打开工作记录", "打开台账", "规范查询"),
    ),
)

# 阶段二 step3：工具元数据归一化（Codex ToolSpec / DSH output schema）。
# 只读工具标 concurrency_safe=True；所有工具统一声明输出约定 {ok, reply, ...}。
_READ_TOOL_NAMES = {
    "attachment_describe", "attachment_read_text", "attachment_read_table",
    "attachment_view_image", "attachment_search", "session_search", "session_get",
    "query_work_records", "query_documents", "query_regulation", "query_hazards",
    "knowledge_search", "knowledge_read", "template_get", "rule_eval", "validate_draft",
    "record_resolve", "process_path", "knowledge_query", "case_match", "text_search", "read_source",
    "table_query", "approval_get", "approval_decide", "read_spill",
    "record_type_catalog", "record_field_template",
    "ask_user", "final", "navigate",
}
_LIMIT_TOOL_NAMES = {
    "knowledge_search", "knowledge_read", "template_get", "rule_eval", "validate_draft",
    "record_resolve", "process_path", "knowledge_query", "case_match", "text_search",
    "read_source", "table_query", "approval_get", "approval_decide",
}
_TOOL_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "reply": {"type": "string"},
    },
    "required": ["ok", "reply"],
    "additionalProperties": True,
}
TOOLS = tuple(
    replace(
        spec,
        concurrency_safe=spec.name in _READ_TOOL_NAMES,
        output_schema=spec.output_schema or _TOOL_OUTPUT_SCHEMA,
    )
    for spec in TOOLS
)

TOOLS = TOOLS + (
    ToolSpec(
        "skill_load",
        "加载领域技能正文；材料复杂、需要记录整理方法时先加载对应技能。",
        {"*name": "技能名，如 supervision-records"},
        None, "read", _skill_load, concurrency_safe=True,
    ),
    ToolSpec(
        "skill_read",
        "读取技能内的参考文档；只读当前任务需要的 reference。",
        {"*name": "技能名", "*path": "references/acceptance.md 这类相对路径"},
        None, "read", _skill_read, concurrency_safe=True,
    ),
)


TOOL_BY_NAME: dict[str, ToolSpec] = {t.name: t for t in TOOLS}


def catalog_for_prompt() -> str:

    blocks = []
    for t in TOOLS:
        params = "、".join(f"{k}={v}" for k, v in t.params.items()) or "（无参数）"
        block = f"- {t.name}：{t.desc}\n  参数：{params}"
        if t.examples:
            block += "\n  示例说法：" + " / ".join(t.examples)
        blocks.append(block)
    return "\n".join(blocks)


async def dispatch(ctx: ToolContext, name: str, args: dict) -> dict:

    spec = TOOL_BY_NAME.get(name)
    if spec is None:
        return _ok("我不太确定要执行哪个操作，你可以换个说法，或到对应页面手动操作。")
    if spec.permission and not ctx.user.has_permission(spec.permission):
        return _ok(f"你没有「{spec.permission}」权限，无法执行该操作，请联系项目负责人开通。")
    try:
        result = await spec.handler(ctx, args or {})
        if name in _LIMIT_TOOL_NAMES and isinstance(result, dict):
            from app.services import tool_output

            result = tool_output.limit_result(result, name)
        if name.startswith("attachment_") and isinstance(result, dict) and result.get("ok"):
            try:
                attachment_id = int((args or {}).get("id"))
            except (TypeError, ValueError):
                attachment_id = 0
            if attachment_id:
                ctx.read_attachment_ids.add(attachment_id)
        return result
    except Exception as exc:
        logger.exception("agent 工具 %s 执行失败", name)
        return _ok(f"执行「{spec.desc.split('（')[0]}」时出错：{getattr(exc, 'detail', None) or type(exc).__name__}。")


def openai_tool_schema(spec: ToolSpec) -> dict[str, Any]:
    """把 ToolSpec 转成 OpenAI 兼容 function schema；复杂工具用 input_schema。"""
    if spec.input_schema:
        params = spec.input_schema
    else:
        properties: dict[str, Any] = {}
        required: list[str] = []
        for raw_name, description in (spec.params or {}).items():
            name = str(raw_name or "").strip()
            if not name:
                continue
            if name.startswith("*"):
                name = name[1:]
                required.append(name)
            properties[name] = {"type": "string", "description": str(description or "")}
        params = {"type": "object", "properties": properties, "required": required}
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.desc,
            "parameters": params,
        },
    }
