
from __future__ import annotations

from typing import Any, Iterable


IDENTITY_FIELDS = ("record_date", "project", "location", "section")
CONTEXT_FIELDS = (
    "owner_unit", "construction_unit", "supervision_unit", "inspector",
    "work_content", "weather", "start_time", "end_time",
)










FORM_ASK_FIELD_SOURCES = {"user_message", "user_message_model", "user_message_deterministic"}


PROJECT_PARTY_FIELDS = {"project", "owner_unit", "construction_unit", "supervision_unit", "supervision_org"}
RECORD_ACTIONS = {"record_work", "create_hazard"}
_EMPTY_VALUES = {"", "null", "none", "unknown", "未知", "未识别", "待定", "n/a"}
_OBJECTIVE_SOURCES = {"watermark", "exif", "watermark_or_exif"}
_EVIDENCE_CONTEXT_KEYS = {
    "owner_unit": ("owner_unit",),
    "construction_unit": ("construction_unit", "contractor"),
    "supervision_unit": ("supervision_unit",),
    "inspector": ("inspector", "person"),
    "weather": ("weather",),
}







_CONFIRM_LEAD = (
    "对", "对的", "是的", "没错", "好的", "好", "嗯", "没问题", "可以", "行",
    "就这样", "就这样吧", "确认", "同意",
)
_TIME_WORDS = (
    "今天", "昨天", "前天", "明天", "上午", "下午", "中午", "晚上", "早上",
    "今早", "今晚", "本周", "上周", "这个月", "上个月",
)
_ASSIGN_WORDS = (
    "帮我", "帮我整理", "按水印", "水印的内容", "接着整理", "继续整理",
    "帮我补", "帮我记", "整理一下", "重新整理", "接着补",
)

_FIELD_LABELS = {
    "record_date": "日期",
    "start_time": "开始时间",
    "end_time": "结束时间",
    "project": "项目",
    "location": "地点",
    "section": "工程部位",
    "owner_unit": "建设单位",
    "construction_unit": "施工单位",
    "supervision_unit": "监理单位",
    "inspector": "检查人员",
    "weather": "天气",
    "work_content": "工作内容",
}


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _usable(value: Any) -> bool:
    return _text(value).lower() not in _EMPTY_VALUES


def looks_like_dialog_instruction(value: Any) -> bool:

    text = _text(value)
    if not text:
        return False
    if any(word in text for word in _ASSIGN_WORDS):
        return True
    if any(word in text for word in _TIME_WORDS):
        return True
    stripped = text.lstrip("，,。.、；;：: ")
    if stripped.startswith(_CONFIRM_LEAD):


        return len(text) > 12 or any(p in text for p in ("，", ",", "的，")) and len(text) > 8
    return False


def _fact_map(facts: Iterable[dict[str, Any]] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in facts or []:
        if not isinstance(item, dict):
            continue
        field = _text(item.get("field"))
        value = item.get("value")
        if field and _usable(value) and field not in out:
            out[field] = value
    return out


def _evidence_texts(evidence_items: Iterable[dict[str, Any]] | None) -> list[str]:

    texts: list[str] = []
    for item in evidence_items or []:
        if not isinstance(item, dict):
            continue
        fields = item.get("watermark_fields")
        if isinstance(fields, dict):
            for value in fields.values():
                if isinstance(value, str) and value.strip():
                    texts.append(value.strip())
        items = item.get("watermark_items")
        if isinstance(items, list):
            for row in items:
                if isinstance(row, dict):
                    value = _text(row.get("value"))
                    if value:
                        texts.append(value)
        note = _text(item.get("note"))
        if note:
            texts.append(note)
    return texts


def _contained_in_evidence(value: str, evidence_items: Iterable[dict[str, Any]] | None) -> bool:

    text = _text(value)
    if not text:
        return False
    return any(text in evidence_text for evidence_text in _evidence_texts(evidence_items))


def _names_overlap(left: str, right: str) -> bool:
    a, b = _text(left), _text(right)
    if not a or not b:
        return False
    return a in b or b in a


def _evidence_identity(item: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    identity = {
        "record_date": _text(item.get("record_date") or item.get("observed_date")),
        "project": _text(item.get("project")),
        "location": _text(item.get("location")),
        "section": _text(item.get("section")),
    }
    field_sources = item.get("field_sources")
    watermark_fields = item.get("watermark_fields")
    watermark_keys = {
        "record_date": ("taken_at", "record_date", "date"),
        "project": ("project", "project_name"),
        "location": ("location", "address"),
        "section": ("section", "work_area"),
    }
    sources: dict[str, str] = {}
    for field, value in identity.items():
        if not _usable(value):
            continue



        source = _text(item.get("source")) if field != "record_date" else ""
        if not source:
            source = _text(field_sources.get(field)) if isinstance(field_sources, dict) else ""
        if not source and field == "record_date" and _text(item.get("observed_date_source")):
            source = _text(item.get("observed_date_source"))
        if not source and isinstance(watermark_fields, dict):
            if any(_text(watermark_fields.get(key)) for key in watermark_keys.get(field, ())):
                source = "watermark"
        sources[field] = source or "evidence"
    return identity, sources


def _evidence_context(item: dict[str, Any]) -> dict[str, str]:

    watermark_fields = item.get("watermark_fields")
    watermark = watermark_fields if isinstance(watermark_fields, dict) else {}
    out: dict[str, str] = {}
    for field, keys in _EVIDENCE_CONTEXT_KEYS.items():
        value = next(
            (_text(item.get(key)) for key in keys if _text(item.get(key))),
            "",
        ) or next(
            (_text(watermark.get(key)) for key in keys if _text(watermark.get(key))),
            "",
        )
        if _usable(value):
            out[field] = value
    activity = _text(item.get("activity"))
    if _usable(activity):
        out["work_content"] = activity
    return out


def _compatible(group: dict[str, str], incoming: dict[str, str]) -> bool:
    shared = 0
    for field in IDENTITY_FIELDS:
        left = _text(group.get(field)).lower()
        right = _text(incoming.get(field)).lower()
        if left and right:
            if left != right:
                return False
            shared += 1
    return shared > 0


def _field_views(
    identity: dict[str, str],
    user_fields: dict[str, Any],
    evidence_sources: dict[str, str] | None = None,
    context_fields: dict[str, dict[str, Any]] | None = None,
    system_fields: dict[str, Any] | None = None,
    evidence_items: Iterable[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    sources = evidence_sources or {}
    system_fields = system_fields or {}

    def add_view(
        field: str,
        preferred_value: Any,
        preferred_source: str,
        status: str,
        *candidates: Any,
    ) -> None:
        values = list(dict.fromkeys(
            _text(value) for value in (preferred_value, *candidates) if _usable(value)
        ))
        field_view: dict[str, Any] = {
            "value": _text(preferred_value),
            "source": preferred_source,
            "status": status,
        }
        if len({_text(value).lower() for value in values}) > 1:



            field_view["candidates"] = values
            field_view["auto_resolved"] = True
        out[field] = field_view

    for field in IDENTITY_FIELDS:
        evidence_value = _text(identity.get(field))
        user_value = user_fields.get(field)
        system_value = system_fields.get(field)
        evidence_source = _text(sources.get(field)) or "evidence"
        objective_evidence = evidence_source in _OBJECTIVE_SOURCES




        if field in PROJECT_PARTY_FIELDS and _usable(user_value):
            if _contained_in_evidence(user_value, evidence_items):
                user_value = ""
        if field in ("location", "section"):
            if _usable(user_value) and _contained_in_evidence(user_value, evidence_items):
                user_value = ""
        if field in PROJECT_PARTY_FIELDS:

            if _usable(user_value):
                add_view(
                    field, user_value, "user_message", "user_stated_candidate",
                    evidence_value, system_value,
                )
            elif _usable(system_value):
                add_view(
                    field, system_value, "system_project", "system_configured",
                    evidence_value,
                )
            elif evidence_value:
                add_view(
                    field, evidence_value, evidence_source,
                    "evidence_extracted" if objective_evidence else "vision_observed",
                    system_value,
                )
        else:

            if evidence_value and (objective_evidence or not _usable(user_value)):
                add_view(
                    field, evidence_value, evidence_source,
                    "evidence_extracted" if objective_evidence else "vision_observed",
                    user_value, system_value,
                )
            elif _usable(user_value):
                add_view(
                    field, user_value, "user_message", "user_stated_candidate",
                    evidence_value, system_value,
                )
            elif _usable(system_value):
                add_view(field, system_value, "system_project", "system_configured")


        if field == "project" and field not in out and evidence_value:
            if _usable(user_value) and _names_overlap(user_value, evidence_value):
                add_view(field, evidence_value, evidence_source, "evidence_extracted",
                         user_value, system_value)




    if out.get("location"):
        _loc_src = _text(out["location"].get("source"))
        _loc_val = _text(out["location"].get("value"))
        if _loc_src in _OBJECTIVE_SOURCES and _loc_val:
            _org_names = [
                _text((system_fields or {}).get(name))
                for name in ("construction_unit", "supervision_unit",
                             "owner_unit", "supervision_org", "project")
            ]
            _org_names += [
                _text((context_fields or {}).get(name, {}).get("value"))
                if isinstance((context_fields or {}).get(name), dict) else ""
                for name in ("construction_unit", "supervision_unit", "owner_unit")
            ]
            _org_names += [_text(identity.get("project"))]
            if any(
                name and (_loc_val == name or _loc_val in name or name in _loc_val)
                for name in _org_names if name
            ):
                out.pop("location", None)
    for field, candidate in (context_fields or {}).items():
        if field in out:
            continue
        values = candidate.get("values") if isinstance(candidate, dict) else None
        value = _text(candidate.get("value")) if isinstance(candidate, dict) else ""
        source = _text(candidate.get("source")) if isinstance(candidate, dict) else ""
        evidence_values = [_text(item) for item in (values or []) if _text(item)]
        if _usable(user_fields.get(field)):
            add_view(
                field, user_fields.get(field), "user_message", "user_stated_candidate",
                value or (evidence_values[0] if evidence_values else ""),
            )
        elif field in PROJECT_PARTY_FIELDS and _usable(system_fields.get(field)):

            add_view(
                field, system_fields.get(field), "system_project", "system_configured",
                value or (evidence_values[0] if evidence_values else ""),
            )
        elif value or evidence_values:
            add_view(
                field, value or evidence_values[0], source or "watermark",
                "evidence_extracted", *evidence_values[1:],
                user_fields.get(field), system_fields.get(field),
            )
        elif _usable(system_fields.get(field)):
            add_view(field, system_fields.get(field), "system_project", "system_configured")
    return out


def _add_context_fields(
    fields: dict[str, dict[str, Any]],
    user_fields: dict[str, Any],
    system_fields: dict[str, Any],
) -> None:
    for field in CONTEXT_FIELDS:
        if field in fields:
            continue
        if _usable(user_fields.get(field)):
            fields[field] = {
                "value": user_fields[field],
                "source": "user_message",
                "status": "user_stated_candidate",
            }
        elif _usable(system_fields.get(field)):
            fields[field] = {
                "value": system_fields[field],
                "source": "system_project",
                "status": "system_configured",
            }


def _add_form_ask_fields(
    fields: dict[str, dict[str, Any]],
    facts: Iterable[dict[str, Any]] | None,
    record_type: str | None,
    turn: dict[str, Any] | None = None,
) -> None:

    rtype = _text(record_type)
    if not rtype or rtype in {"待定", "chat", "未知"}:
        return
    from app.services import record_field_spec
    try:
        form_code = record_field_spec.form_for_record_type(rtype)
    except Exception:
        return
    if not form_code:
        return
    user_sources: dict[str, dict[str, Any]] = {}
    turn_data = turn if isinstance(turn, dict) else {}
    turn_kind = _text(turn_data.get("kind"))


    answer_fields = {
        _text(item.get("field"))
        for item in (turn_data.get("field_answers") or [])
        if isinstance(item, dict) and _text(item.get("field"))
    }
    if not turn_kind and not answer_fields and not (turn_data.get("directives")):
        from app.services.agent_turn import has_turn_judgement

        if not has_turn_judgement(turn_data):
            turn_data = {}
    instruction_turn = turn_kind in {"instruct", "confirm", "control"}
    for item in facts or []:
        if not isinstance(item, dict):
            continue
        field = _text(item.get("field"))
        value = _text(item.get("value"))
        source = _text(item.get("source"))
        if not field or not _usable(value):
            continue
        if source not in FORM_ASK_FIELD_SOURCES:
            continue
        if turn_data:
            if instruction_turn and field not in answer_fields:
                continue
        elif looks_like_dialog_instruction(value):

            continue
        if field not in user_sources:
            user_sources[field] = {
                "value": value,
                "source": source,
                "status": str(item.get("status") or "user_stated_candidate"),
            }
    if not user_sources:
        return
    for spec in record_field_spec.fields_of(form_code):
        canonical = _text(spec.get("canonical"))
        label = _text(spec.get("label"))
        if not canonical or canonical in fields:
            continue
        if spec.get("kind") != "ask":
            continue
        if any(k in label for k in ("照片", "签章", "签字")):
            continue
        view = user_sources.get(canonical)
        if view is not None:
            fields[canonical] = dict(view)


def build_item_plan(
    *,
    facts: Iterable[dict[str, Any]] | None,
    evidence: Iterable[dict[str, Any]] | None,
    record_type: str | None = None,
    record_type_confidence: float = 0.0,
    action_ids: Iterable[str] | None = None,
    system_facts: Iterable[dict[str, Any]] | None = None,
    turn: dict[str, Any] | None = None,
) -> dict[str, Any]:

    fact_map = _fact_map(facts)
    system_map = _fact_map(system_facts)
    actions = {str(item) for item in (action_ids or [])}
    evidence_items = [item for item in (evidence or []) if isinstance(item, dict)]
    wants_record = bool(actions.intersection(RECORD_ACTIONS)) or bool(record_type)

    if not evidence_items:
        if not wants_record:
            return {
                "items": [], "candidate_count": 0, "unassigned_evidence_indexes": [],
                "requires_confirmation": False, "issues": [],
                "grouping_fields": list(IDENTITY_FIELDS), "write_allowed": False,
            }
        # 🔴 2026-12-10 记录日期由系统当前时间自动补齐，不再作为缺口追问；
        # 位置与部位仍需用户/证据确认。
        missing = [field for field in ("location", "section") if not _usable(fact_map.get(field))]
        fields = _field_views({}, fact_map, system_fields=system_map)
        _add_context_fields(fields, fact_map, system_map)
        _add_form_ask_fields(fields, facts, record_type, turn=turn)
        return {
            "items": [{
                "id": "item_1",
                "record_type": record_type,
                "record_type_confidence": record_type_confidence,
                "fields": fields,
                "evidence_indexes": [],
                "missing_fields": missing,
                "confidence": 0.75,
                "status": "candidate",
            }],
            "candidate_count": 1,
            "unassigned_evidence_indexes": [],
            "requires_confirmation": True,
            "issues": [],
            "grouping_fields": list(IDENTITY_FIELDS),
            "write_allowed": False,
        }

    groups: list[dict[str, Any]] = []
    unassigned: list[int] = []
    for index, item in enumerate(evidence_items):
        identity, sources = _evidence_identity(item)
        known = {key: value for key, value in identity.items() if _usable(value)}
        if not known:
            unassigned.append(index)
            continue
        item_type = _text(item.get("record_type"))

        def _same_item(group: dict[str, Any]) -> bool:
            if not _compatible(group["identity"], identity):
                return False


            group_type = _text(group.get("record_type"))
            if item_type and group_type and item_type != group_type:
                return False
            return True

        target = next((group for group in groups if _same_item(group)), None)
        if target is None:
            target = {
                "identity": {}, "sources": {}, "evidence_indexes": [], "notes": [],
                "context": {}, "record_type": item_type,
            }
            groups.append(target)
        elif not _text(target.get("record_type")) and item_type:
            target["record_type"] = item_type
        target["evidence_indexes"].append(index)
        for field, value in known.items():
            target["identity"].setdefault(field, value)
            if field not in target["sources"] and sources.get(field):
                target["sources"][field] = sources[field]
        note = _text(item.get("activity") or item.get("observation") or item.get("note"))
        if note:
            target["notes"].append(note[:500])
        for field, value in _evidence_context(item).items():
            bucket = target["context"].setdefault(field, {"values": [], "source": "watermark"})
            if value not in bucket["values"]:
                bucket["values"].append(value)

    items: list[dict[str, Any]] = []
    for index, group in enumerate(groups, 1):
        identity = group["identity"]
        context: dict[str, dict[str, Any]] = {}
        for field, bucket in (group.get("context") or {}).items():
            values = list(bucket.get("values") or [])
            context[field] = {
                "value": values[0] if values else "",
                "values": values,
                "source": bucket.get("source") or "watermark",
            }
        fields = _field_views(
            identity, fact_map, group.get("sources"), context, system_map,
            evidence_items=[
                evidence_items[i] for i in group["evidence_indexes"]
                if 0 <= i < len(evidence_items)
            ],
        )
        _add_context_fields(fields, fact_map, system_map)



        _group_type = _text(group.get("record_type"))
        _add_form_ask_fields(fields, facts, _group_type or record_type, turn=turn)
        # 2026-12-10：record_date 由系统补齐，不进缺口；只看 location/section。
        missing = [field for field in ("location", "section") if field not in fields]
        issues = []
        for field, value in fields.items():
            if not isinstance(value, dict) or value.get("status") != "conflict":
                continue
            source = _text(value.get("source"))
            source_label = "图片水印/EXIF" if source in _OBJECTIVE_SOURCES else (
                "系统项目资料" if source in {"system_project", "user_profile"} else "用户描述"
            )
            issues.append(
                f"{_FIELD_LABELS.get(field, field)}存在多个候选值，当前优先采用{source_label}，需用户确认后才能建档"
            )
        items.append({
            "id": f"item_{index}",
            "record_type": _group_type or record_type,
            "record_type_confidence": record_type_confidence,
            "fields": fields,
            "evidence_indexes": group["evidence_indexes"],
            "notes": group["notes"],
            "missing_fields": missing,
            "issues": issues,
            "confidence": 0.9 if len(group["evidence_indexes"]) > 1 else 0.78,
            "status": "candidate",
        })



    _item_types = {_text(item.get("record_type")) for item in items if _text(item.get("record_type"))}
    if len(_item_types) > 1:
        record_type = None
    plan_issues: list[str] = []
    if unassigned and not groups:
        fields = _field_views({}, fact_map, system_fields=system_map)
        _add_context_fields(fields, fact_map, system_map)
        _add_form_ask_fields(fields, facts, record_type, turn=turn)
        items.append({
            "id": "item_1",
            "record_type": record_type,
            "record_type_confidence": record_type_confidence,
            "fields": fields,
            "evidence_indexes": unassigned,
            "notes": [],
            "missing_fields": [field for field in ("location", "section") if not _usable(fact_map.get(field))],
            "issues": ["资料中未提取到可用于分组的项目、地点或部位"],
            "confidence": 0.35,
            "status": "needs_identity",
        })
        unassigned = []
        plan_issues.append("资料缺少可分组的身份字段，需用户确认是否合并或补充信息")
    elif unassigned:
        plan_issues.append(f"{len(unassigned)} 份资料的日期、项目、地点和部位均未提取到，需确认归属")
    if len(items) > 1:
        plan_issues.append(f"识别到 {len(items)} 个可能事项；合并或拆分必须由用户确认")

    return {
        "items": items,
        "candidate_count": len(items),
        "unassigned_evidence_indexes": unassigned,
        "requires_confirmation": bool(items),
        "issues": plan_issues,
        "grouping_fields": list(IDENTITY_FIELDS),
        "write_allowed": False,
    }
