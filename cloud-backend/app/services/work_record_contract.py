"""work_record 表单合同解析（从 agent_tools 拆出）。

纯计算 + 错误结果，不写 DB；调用方负责把 error 返回给用户。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.services.agent_form_requirements import resolve_event_form
from app.services.agent_reply_variants import missing_field_ask
from app.services.agent_tool_base import need_more as _need_more
from app.services.record_types import STATION
from app.services.record_fields import project_fields


@dataclass(frozen=True)
class ContractResult:
    values: dict[str, Any]
    snapshot: dict[str, Any]
    error: dict | None


def resolve_work_record_contract(
    args: dict,
    *,
    record_type: str,
    record_date: date,
    section: str,
    location: str,
    content: str,
    form: str,
    write_through: bool,
    project: Any,
    extracted: dict[str, str],
    draft_version: int,
) -> ContractResult:
    if not form:
        return ContractResult({}, {}, None)
    project_values = project_fields(project)
    resolved_form = resolve_event_form(
        {"evidence": [], "system_project": project_values},
        {
            "record_type": record_type,
            "record_type_confirmed": True,
            "date": record_date.isoformat(),
            "section": section,
            "location": location,
            "content": content,
            "forms": [form],
            "entity_fields": project_values,
            "fields": {form: args},
        },
    )
    if write_through:
        for key in ("missing_fields", "missing_labels", "invalid_fields", "conflicts"):
            resolved_form[key] = []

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
            label = conflict.get("label") or conflict.get("canonical")
            return ContractResult(
                {}, {},
                _need_more(
                    [label],
                    f"{label}我这边读到几个不同的说法"
                    f"（{'、'.join(candidates) if candidates else '以你说的为准'}），你说一下按哪个算就行。",
                ),
            )
        invalid = next(iter(resolved_form.get("invalid_fields") or []), None)
        field = next(
            (item for item in resolved_form.get("fields") or []
             if item.get("missing") or item.get("validation_error")),
            None,
        )
        if invalid or field:
            item = invalid or field or {}
            label = item.get("label") or item.get("canonical") or "必填项"
            return ContractResult(
                {}, {},
                _need_more(
                    [label],
                    item.get("message") or item.get("validation_error")
                    or missing_field_ask(str(label), draft_version),
                ),
            )
        return ContractResult(
            {}, {},
            _need_more(
                ["表式字段"],
                str(resolved_form.get("materialization_error") or "请补全该表式字段"),
            ),
        )

    values = {
        key: value for key, value in (resolved_form.get("values") or {}).items()
        if value not in (None, "")
    }
    snapshot = {
        "form_code": form,
        "form_contract_version": resolved_form.get("contract_version") or "",
        "confirmed_fields": {
            **(dict(resolved_form.get("values") or {})),
            **({k: v for k, v in extracted.items()
                if v and k in ("worker_count", "material_info", "qa_onsite",
                               "self_check", "slump", "test_blocks", "mechanical",
                               "safety_onsite")} if record_type == STATION else {}),
        },
        "field_sources": dict(resolved_form.get("sources") or {}),
        "form_requirements": resolved_form,
    }
    return ContractResult(values, snapshot, None)
