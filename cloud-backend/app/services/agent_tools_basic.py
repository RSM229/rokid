"""基础工具（ask/final/记录类型目录/字段模板）。"""
from __future__ import annotations

from app.services import agent_request_plan, record_field_spec
from app.services.agent_tool_base import ToolContext, ok as _ok
from app.services.agent_tools_read import _norm_record_type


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
