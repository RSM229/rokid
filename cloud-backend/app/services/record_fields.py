"""监理记录字段口径。草稿可补录，提交前校验；结论与签章不得自动代办。"""
import json
import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException

CN_TZ = timezone(timedelta(hours=8))
ACCEPTANCE_RESULTS = ("合格", "不合格", "待整改")

# 系统填充口径的数据源：哪些栏位由系统带出、缺哪些要追问。
_POLICY_PATH = Path(__file__).resolve().parents[1] / "data" / "record_field_policy.json"


@lru_cache(maxsize=1)
def field_policy() -> dict:
    try:
        return json.loads(_POLICY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _record_policy(record_type: str) -> dict:
    records = field_policy().get("records") or {}
    key = str(record_type or "")
    policy = records.get(key)
    if isinstance(policy, dict):
        return policy
    # 别名兜底：知识包会把「巡视」规范化成「日常巡视记录」，口径仍按「巡视」取。
    for name, value in records.items():
        if name and name in key and isinstance(value, dict):
            return value
    return {}


def system_fill_sources(record_type: str) -> dict[str, str]:
    """返回「系统带出」的栏位 → 取值方式（form_template/system_now/current_user）。"""
    fill = _record_policy(record_type).get("system_fill") or {}
    return {str(key): str(value) for key, value in fill.items() if key and value}


def ask_when_missing(record_type: str) -> dict[str, str]:
    """返回「缺失时要追问用户」的栏位 → 追问话术。"""
    questions = _record_policy(record_type).get("ask_when_missing") or {}
    return {str(key): str(value) for key, value in questions.items() if key and value}


def default_when_missing(record_type: str) -> dict[str, str]:
    """返回「缺失时按系统口径补默认值」的栏位 → 默认值（如巡视无问题时填符合要求）。"""
    defaults = _record_policy(record_type).get("default_when_missing") or {}
    return {str(key): str(value) for key, value in defaults.items() if key and value}


def _time_windows(record_type: str) -> list[dict]:
    return [
        item for item in (_record_policy(record_type).get("time_windows") or [])
        if isinstance(item, dict) and item.get("start") and item.get("end")
    ]


def phrase_window(record_type: str, text: str) -> tuple[str, str] | None:
    """用户明确说「上午/下午」时返回对应时段（关键词见口径配置）。"""
    content = str(text or "")
    if not content:
        return None
    for item in _time_windows(record_type):
        keywords = [str(word) for word in (item.get("keywords") or []) if word]
        if any(word in content for word in keywords):
            return str(item["start"]), str(item["end"])
    return None


def period_window(record_type: str, at: datetime | None = None) -> tuple[str, str] | None:
    """按口径返回当前时段（上午 08:00-12:00 / 下午 13:00-18:00）。"""
    windows = _time_windows(record_type)
    if not windows:
        return None
    clock = (at or now_local()).strftime("%H:%M")
    for item in windows:
        if clock < str(item["end"]):
            return str(item["start"]), str(item["end"])
    last = windows[-1]
    return str(last["start"]), str(last["end"])


def strip_vague_times(fields: dict, record_type: str) -> dict:
    """丢弃「早上/下午」这类模糊时间值，交给按时段补默认时间。"""
    phrases = tuple(
        str(item) for item in (_record_policy(record_type).get("vague_time_phrases") or []) if item
    )
    if not phrases:
        return dict(fields or {})
    cleaned = {}
    for key, value in (fields or {}).items():
        text = str(value or "").strip()
        if "time" in key or "时间" in key:
            if text and any(phrase in text for phrase in phrases):
                # 只有能直接解析的「HH:MM」才保留；「上午」「下午三点」交给时段口径。
                if not re.fullmatch(r"\d{1,2}[:：]\d{2}", text):
                    continue
        cleaned[key] = value
    return cleaned


def apply_missing_defaults(values: dict, record_type: str) -> dict:
    """给缺失栏位补口径默认值；用户/材料已给值的栏位不动。"""
    filled = dict(values or {})
    for key, value in default_when_missing(record_type).items():
        if not str(filled.get(key) or "").strip():
            filled[key] = value
    return filled


def strip_system_placeholders(fields: dict, record_type: str) -> dict:
    """去掉模型把「系统填充口径」写成字段值的说明文字。

    模型会把提示词里的「按系统当前时间自动记录」当成字段值填进 fields，
    落库后详情页就显示这句话而不是真实时间。这些说明不是业务数据，直接丢弃，
    由系统填充/追问逻辑接管；用户或材料给出的真实值不受影响。
    """
    sources = system_fill_sources(record_type)
    if not sources:
        return dict(fields or {})
    phrases = tuple(str(item) for item in (field_policy().get("placeholder_phrases") or []) if item)
    cleaned = {}
    for key, value in (fields or {}).items():
        text = str(value or "").strip()
        if key in sources and text and any(phrase in text for phrase in phrases):
            continue
        cleaned[key] = value
    return cleaned


def missing_field_questions(record_type: str, values: dict) -> list[str]:
    """按口径列出缺失栏位的追问话术（有值就不再问）。"""
    questions = []
    for key, question in ask_when_missing(record_type).items():
        if not str((values or {}).get(key) or "").strip():
            questions.append(question)
    return questions


def now_local():
    return datetime.now(CN_TZ).replace(tzinfo=None)


def event_date_for_proposal(item: dict, record_type: str) -> tuple[str, str]:
    """提案日期：缺日期时一律按系统当前时间自动带出，不再反问用户（2026-12-10 推广到全部记录类型）。

    用户/材料明确给出的日期优先保留（历史补录记录不能被今天覆盖）；只有
    没给出日期时才用服务端东八区当前日期，来源标记为 system_current。
    """
    value = str(item.get("date") or item.get("record_date") or "").strip()
    if not value:
        return now_local().date().isoformat(), "system_current"
    return value, str(item.get("date_source") or "agent")


def business_date(record):
    value = getattr(record, "record_date", None)
    if value:
        return value if isinstance(value, date) else date.fromisoformat(str(value))
    return (getattr(record, "station_start_time", None) or
            getattr(record, "inspection_start_time", None) or
            getattr(record, "created_at", None) or now_local()).date()


# 候选的顶层字段与 fields（字段模板）可能用不同名字；落库前按这里统一兜底。
_EVENT_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "section": ("section", "work_area", "station_part", "part"),
    "location": ("location", "address"),
    "content": ("content", "work_content", "inspection_content", "activity"),
    "problems": ("problems", "problem", "issue", "inspection_remark"),
    "treatment": ("treatment", "handling"),
}


def coalesce_event_field(item, fields, name: str) -> str:
    """取候选值：顶层字段为空时，用 fields 里的同一字段/同义键兜底。

    模型按 record_field_template 把内容填进 fields（如 content/section），
    如果落库只读顶层 content/section，用户说了却带不出来（巡视内容为空）。
    """
    candidates = (name, *_EVENT_FIELD_ALIASES.get(name, ()))
    for source in (item, fields):
        if not isinstance(source, dict):
            continue
        for key in candidates:
            value = source.get(key)
            if value in (None, ""):
                continue
            text = str(value).strip()
            if text:
                return text
    return ""


# 「无异常」类结论：不是「发现问题」，落文书正文时不冠「发现问题：」前缀（与 agent_tools._NO_ISSUE_HINTS 同口径）
_NO_ISSUE_HINTS = ("符合要求", "无异常", "没有发现问题", "没有问题", "无问题", "未发现问题", "正常", "一切正常")
_INSTRUCTION_ONLY_HINTS = (
    "记录这个工作", "记录今天的工作", "帮我记录", "生成记录", "生成工作记录",
    "整理一下", "帮我整理", "创建记录", "建立记录", "记录一下",
)


def is_instruction_only(value) -> bool:
    """Whether text is only a command to the agent, not a business field value."""
    text = str(value or "").strip()
    if not text:
        return False
    compact = "".join(text.split()).strip("，。；;：:")
    return compact in {item.strip("，。；;：:") for item in _INSTRUCTION_ONLY_HINTS}


def problem_text(record):
    problems = str(getattr(record, "problems", "") or "").strip()
    treatment = str(getattr(record, "treatment", "") or "").strip()
    lines = []
    if problems and not is_instruction_only(problems):
        if any(k in problems for k in _NO_ISSUE_HINTS):
            lines.append(problems)  # 「符合要求」原样落正文，避免出现「发现问题：符合要求」的自相矛盾
        else:
            lines.append(f"发现问题：{problems}")
    if treatment and not is_instruction_only(treatment):
        lines.append(f"处理情况：{treatment}")
    return "\n".join(lines)


def validate_times(start, end):
    if (start and start.tzinfo) or (end and end.tzinfo):
        raise HTTPException(400, "现场时间请使用北京时间，不带时区偏移")
    if start and end and end < start:
        raise HTTPException(400, "结束时间不能早于开始时间")


def auto_content_text(form_code: str) -> str:
    """表式中由系统生成的内容栏（如房建巡视六项检查内容）的预印原文。

    这类栏目不能由模型自拟；候选、回执、落库统一用表式原文。
    """
    if not form_code:
        return ""
    try:
        from app.services import record_field_spec

        for field in record_field_spec.fields_of(form_code):
            if field.get("canonical") != "content" or field.get("kind") != "auto":
                continue
            raw = str(field.get("raw_label") or field.get("label") or "").strip()
            if "：" in raw:
                raw = raw.split("：", 1)[-1].strip()
            return raw
    except Exception:  # noqa: BLE001 — 字段清单不可用时保持模型原文
        return ""
    return ""


def _format_content_items(value: str) -> str:
    """把「（1.… 2.… 6.其他）」拆成带序号的分行清单，去掉外层括号。"""
    text = str(value or "").strip().strip("（）() ")
    parts = [part.strip() for part in re.split(r"\s*(?=\d+[.、])", text) if part.strip()]
    if len(parts) <= 1:
        return text
    items = [re.sub(r"^\d+[.、]\s*", "", part) for part in parts]
    return "\n".join(f"{index}. {item}" for index, item in enumerate(items, 1) if item)


def xunshi_system_content(form_code: str) -> str:
    """巡视类「巡视内容」的系统预印原文（六项检查内容）。

    优先取字段清单里 kind=auto 的内容栏（房建 GD-B-214）；市政等表单没有
    标 auto 时，回退到知识包里「巡视记录 / 巡视内容 / 系统生成」的标签原文。
    """
    text = auto_content_text(form_code)
    if text:
        return _format_content_items(text)
    try:
        from app.services.knowledge_compiler.runtime import load_pack

        pack = load_pack()
        for field in (pack.get("objects") or {}).get("fields") or []:
            if str(field.get("record_type") or "") != "巡视记录":
                continue
            if str(field.get("section") or "") != "巡视内容":
                continue
            if not field.get("system_generated"):
                continue
            label = str(field.get("label") or "").strip()
            if label:
                body = label.split("：", 1)[-1].strip() if "：" in label else label
                return _format_content_items(body)
    except Exception:  # noqa: BLE001 — 知识包不可用时由调用方回退
        return ""
    return ""


def validate_record(record, project):
    """对正式提交校验。缺失数据不以默认合格、默认人数或虚构单位替代。"""
    missing = []
    content = record.content_json if isinstance(record.content_json, dict) else {}
    confirmed = {}
    for key in ("form_context", "form_field_candidates", "field_resolutions"):
        value = content.get(key)
        if isinstance(value, dict):
            confirmed.update(value)
    construction_unit = (
        getattr(project, "construction_unit", None)
        or confirmed.get("construction_unit")
        or confirmed.get("contractor")
    )
    if not project_context(project).get("project_name"):
        missing.append("工程项目名称")
    rtype = record.record_type
    if rtype in ("巡视", "旁站") and not construction_unit:
        missing.append("施工单位")
    if rtype == "巡视":
        if not record.section:
            missing.append("巡视工程部位")
        if not record.work_content:
            missing.append("巡视内容")
        # 施工人数：房建 GD-B-214 巡视记录表无此栏，仅在填写时校验格式，不作必填
    elif rtype == "旁站":
        if not (record.station_location or record.section):
            missing.append("旁站关键部位")
        from app.services import form_routing

        if (not record.station_process
                and form_routing.default_record_form("旁站", project) != "shijian_9_pangzhan"):
            missing.append("旁站关键工序")
    elif rtype == "验收":
        if not record.section:
            missing.append("验收部位")
        if not ((record.content_json or {}).get("acceptance_content") or record.work_content):
            missing.append("验收内容")
        if not record.acceptance_participants:
            missing.append("验收单位及人员")
        if record.acceptance_result not in ACCEPTANCE_RESULTS:
            missing.append("人工确认的验收结论")
    if missing:
        raise HTTPException(400, "请补全：" + "、".join(missing))
    validate_times(record.station_start_time, record.station_end_time)
    validate_times(record.inspection_start_time, record.inspection_end_time)


def project_fields(project):
    return project_context(project)


_PROJECT_FIELD_ALIASES = {
    "project_name": ("project_name", "name", "project", "engineering_name", "工程名称"),
    "owner_unit": ("owner_unit", "owner_unit_name", "建设单位", "建设方"),
    "construction_unit": ("construction_unit", "contractor", "contractor_unit", "施工单位"),
    "supervision_unit": ("supervision_unit", "supervision_unit_name", "监理单位"),
    "supervision_org": ("supervision_org", "supervision_department", "项目监理机构"),
    "acceptance_participants": ("acceptance_participants", "acceptance_unit", "验收单位及人员"),
}


def project_context(project) -> dict[str, str]:
    """Normalize optional project facts from ORM objects or external dictionaries."""
    result = {}
    for canonical, aliases in _PROJECT_FIELD_ALIASES.items():
        value = ""
        for alias in aliases:
            raw = project.get(alias) if isinstance(project, dict) else getattr(project, alias, None)
            value = _clean_field_value(raw)
            if value:
                break
        result[canonical] = value
    return result


_BUSINESS_FIELD_ALIASES = {
    "project_name": ("project_name", "project", "engineering_name", "工程名称"),
    "owner_unit": ("owner_unit", "owner_unit_name", "建设单位"),
    "construction_unit": (
        "construction_unit", "contractor", "contractor_unit", "施工单位",
    ),
    "supervision_unit": (
        "supervision_unit", "supervision_unit_name", "监理单位",
    ),
    "supervision_org": ("supervision_org", "项目监理机构"),
    "inspector": (
        "inspector", "person", "checker", "inspection_person", "检查人员",
    ),
    "weather": ("weather",),
    "location": ("location", "address", "地点"),
    "section": ("section", "work_area", "施工区域", "部位"),
}


def _clean_field_value(value) -> str:
    text = str(value if value is not None else "").strip()
    return "" if text.lower() in {"unknown", "none", "null", "未知", "未识别"} else text


def _identity_key(value: str) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def _content_evidence_maps(record) -> list[tuple[str, dict]]:
    """Return evidence maps in descending authority order.

    ``field_resolutions`` is the user's confirmed decision. Watermark evidence
    comes next; candidate maps are only fallback material.
    """
    content = record.content_json if isinstance(record.content_json, dict) else {}
    maps: list[tuple[str, dict]] = []
    for key, source in (
        ("confirmed_fields", "user_confirmed"),
        ("field_resolutions", "user_confirmed"),
        ("prov_fields", "user_confirmed"),
        ("extracted_watermark_fields", "watermark"),
    ):
        value = content.get(key)
        if isinstance(value, dict):
            maps.append((source, value))
    for item in content.get("evidence_watermark_fields") or []:
        if isinstance(item, dict) and isinstance(item.get("fields"), dict):
            maps.append(("watermark", item["fields"]))
    for key in ("form_context", "extracted_fields", "form_field_candidates"):
        value = content.get(key)
        if isinstance(value, dict):
            maps.append(("candidate", value))
    return maps


def _collect_business_candidates(record) -> dict[str, list[dict[str, str]]]:
    candidates = {field: [] for field in _BUSINESS_FIELD_ALIASES}
    for default_source, fields in _content_evidence_maps(record):
        for canonical, aliases in _BUSINESS_FIELD_ALIASES.items():
            for alias in aliases:
                raw = fields.get(alias)
                if isinstance(raw, dict):
                    value = _clean_field_value(raw.get("value"))
                    source = _clean_field_value(raw.get("source")) or default_source
                else:
                    value = _clean_field_value(raw)
                    source = default_source
                if not value:
                    continue
                if default_source == "user_confirmed":
                    candidates[canonical] = [
                        item for item in candidates[canonical]
                        if _identity_key(item["value"]) != _identity_key(value)
                    ]
                    candidates[canonical].insert(0, {"value": value, "source": source})
                    break
                if not any(
                    _identity_key(existing["value"]) == _identity_key(value)
                    for existing in candidates[canonical]
                ):
                    candidates[canonical].append({"value": value, "source": source})
                break
    return candidates


def business_record_fields(record, project=None) -> dict:
    """Resolve display/export facts while keeping ``project_id`` as scope.

    A WorkRecord always belongs to the project selected by ``project_id``.  An
    old watermark project name is evidence, not the formal project label.  The
    only exception is an explicit Agent decision saved in ``field_resolutions``
    or ``prov_fields``; that decision remains auditable and overrides the label.
    """
    system = project_fields(project)
    candidates = _collect_business_candidates(record)
    content = record.content_json if isinstance(record.content_json, dict) else {}
    explicit_project = ""
    field_sources = content.get("field_sources")
    field_sources = field_sources if isinstance(field_sources, dict) else {}
    project_source = str(
        field_sources.get("project_name") or field_sources.get("project") or ""
    ).strip()
    confirmed_fields = content.get("confirmed_fields")
    if isinstance(confirmed_fields, dict):
        for alias in _BUSINESS_FIELD_ALIASES["project_name"]:
            raw = confirmed_fields.get(alias)
            explicit_project = _clean_field_value(
                raw.get("value") if isinstance(raw, dict) else raw
            )
            if explicit_project:
                break
    for key in ("field_resolutions",):
        if explicit_project or project_source not in {"user_message", "user_confirmed"}:
            break
        fields = content.get(key)
        if not isinstance(fields, dict):
            continue
        for alias in _BUSINESS_FIELD_ALIASES["project_name"]:
            raw = fields.get(alias)
            value = _clean_field_value(raw.get("value") if isinstance(raw, dict) else raw)
            if value:
                explicit_project = value
                break
        if explicit_project:
            break
    resolved: dict[str, str] = {}
    conflicts: dict[str, dict] = {}
    candidate_values: dict[str, list[str]] = {}

    for field, values in candidates.items():
        deduped: list[dict[str, str]] = []
        for item in values:
            if not any(
                _identity_key(item["value"]) == _identity_key(existing["value"])
                for existing in deduped
            ):
                deduped.append(item)
        system_value = _clean_field_value(system.get(field))
        confirmed_value = next(
            (item["value"] for item in deduped if item.get("source") == "user_confirmed"),
            "",
        )
        if field == "project_name":
            # Never let a legacy watermark quietly become the formal project
            # after the user has switched projects.  A confirmed Agent choice is
            # the only non-system value that may remain as the formal label.
            preferred = explicit_project or confirmed_value or system_value or (deduped[0]["value"] if deduped else "")
        else:
            preferred = confirmed_value or (deduped[0]["value"] if deduped else system_value)
        resolved[field] = preferred
        candidate_values[field] = [item["value"] for item in deduped]
        if field == "project_name":
            station_project = _clean_field_value(getattr(record, "station_project_name", None))
            if station_project and not any(
                _identity_key(station_project) == _identity_key(existing)
                for existing in candidate_values[field]
            ):
                candidate_values[field].append(station_project)
        if not preferred and field == "project_name":
            preferred = resolved[field] = _clean_field_value(
                getattr(record, "station_project_name", None)
            )
            if preferred:
                candidate_values[field].append(preferred)
        distinct: list[str] = []
        for value in [preferred, system_value, *candidate_values[field]]:
            if value and not any(
                _identity_key(value) == _identity_key(existing)
                for existing in distinct
            ):
                distinct.append(value)
        if len(distinct) > 1:
            conflicts[field] = {
                "preferred": preferred,
                "system": system_value,
                "candidates": distinct,
            }

    business_project = resolved.get("project_name") or system.get("project_name") or ""
    system_project = system.get("project_name") or ""
    watermark_project = next(
        (
            value for value in candidate_values.get("project_name", [])
            if system_project and _identity_key(value) != _identity_key(system_project)
        ),
        "",
    )
    mismatch = bool(
        watermark_project and system_project
        and _identity_key(watermark_project) != _identity_key(system_project)
    )
    return {
        **resolved,
        "project_name": business_project,
        "business_project_name": business_project,
        "system_project_name": system_project,
        "watermark_project_name": watermark_project,
        "project_mismatch": mismatch,
        "field_conflicts": conflicts,
        "field_candidates": candidate_values,
    }


def invalidate_document(doc):
    """保留签署历史，旧版本签章不可再用于新内容。"""
    doc.content_revision = (doc.content_revision or 1) + 1
    doc.archive_sync_status = "pending"
    doc.archive_sync_error = "文书内容已修订，等待重新生成并同步"
    doc.pdf_path = None
    doc.docx_path = None
    doc.signed_pdf_path = None
    doc.signed_at = None
    doc.signed_by = None
    doc.reviewed_at = None
    doc.reviewed_by = None
    if doc.content:
        content = dict(doc.content)
        content.pop("review_date", None)
        doc.content = content


def validate_document(doc):
    """正式文书的完整性校验，也覆盖绕过工作记录直接提交的路径。"""
    import math
    c = doc.content or {}
    required = [("project_name", "工程项目名称"), ("date", "业务日期")]
    if doc.doc_type in ("旁站记录", "巡视记录"):
        required += [("construction_unit", "施工单位"), ("section", "工程部位")]
    if doc.doc_type == "巡视记录":
        required += [("content", "巡视内容")]
        # 施工人数：房建 GD-B-214 无此栏 → 非必填；填了才校验是否为非负整数
        count = c.get("worker_count")
        if count not in (None, ""):
            try:
                if isinstance(count, bool) or int(count) != float(count) or int(count) < 0:
                    raise ValueError()
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, "施工人数须为非负整数")
    elif doc.doc_type == "旁站记录":
        # 市政监-9 的「旁站监理的部位或工序」合并在一栏（section）；
        # 房建 GD-B-212 才有独立的「旁站关键工序」栏。
        if getattr(doc, "form_code", "") != "shijian_9_pangzhan":
            required += [("station_process", "旁站关键工序")]
    elif doc.doc_type == "验收记录":
        required += [("section", "验收部位"), ("acceptance_content", "验收内容"), ("acceptance_participants", "验收单位及人员")]
        if c.get("acceptance_result") not in ACCEPTANCE_RESULTS:
            raise HTTPException(400, "请人工确认验收结论")
    elif doc.doc_type == "平行检查记录":
        required += [("section", "检查部位"), ("acceptance_content", "检查项目"), ("record", "检查记录")]
        if c.get("conclusion") not in ("合格", "不合格"):
            raise HTTPException(400, "请人工确认平行检查结论")
    elif doc.doc_type == "监理日志":
        required += [("weather_morning", "天气"), ("construction_progress", "施工进展"), ("supervision_section", "监理工作情况"), ("problems_section", "存在问题及处理情况")]
        try:
            high, low = float(c.get("temperature_high", "")), float(c.get("temperature_low", ""))
            if not math.isfinite(high) or not math.isfinite(low) or high < low:
                raise ValueError()
        except (ValueError, TypeError):
            raise HTTPException(400, "请补填有效气温，最高气温不能低于最低气温")
    elif "通知单" in doc.doc_type:
        required += [("construction_unit", "施工单位"), ("supervision_org", "项目监理机构"), ("section", "问题部位")]
        if not (c.get("problems") or c.get("problem_desc") or c.get("hazard_description")):
            required.append(("problems", "存在问题"))
    missing = [label for key, label in required if c.get(key) is None or not str(c.get(key, "")).strip()]
    if missing:
        raise HTTPException(400, "请补全文书：" + "、".join(missing))
    try:
        date.fromisoformat(str(c["date"]))
    except (TypeError, ValueError):
        raise HTTPException(400, "业务日期格式无效")

