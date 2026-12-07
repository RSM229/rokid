"""省统表文书工具（从 agent_tools 拆出）。"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from app.models.document import Document, DocStatus
from app.services import provform_schema
from app.services.agent_dates import parse_date
from app.services.agent_tool_base import ToolContext, need_more as _need_more, ok as _ok
from app.services.audit_log import audit
from app.services.period_report_service import doc_type_for
from app.services.record_fields import project_fields
from app.services.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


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
            parsed = parse_date(given)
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
        parsed = parse_date(str(out.get(date_key) or ""))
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
    async with UnitOfWork(ctx.db) as uow:
        ctx.db.add(doc)
        await uow.flush()
        await audit(ctx.db, ctx.user, "agent_write", {
            "tool": "create_provform_doc", "entity": "document", "id": doc.id,
        })
        await uow.commit()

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
