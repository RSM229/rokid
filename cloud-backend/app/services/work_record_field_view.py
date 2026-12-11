"""工作记录详情页「按字段清单」渲染的字段视图（2026-11-16）。

唯一真源：``app/services/record_field_spec.py`` 的 ``FORMS`` —— 它由
「监理通各记录关键字（草稿）(1).xlsx /『字段清单』」生成（勿手改生成物）。
本模块**不另造第二份字段表**，只做两件事：

1. 按 xlsx 原表的分组（基本信息／施工情况／监理情况／问题与处理／签章…）
   与字段顺序，把每条记录拼成分组视图；字段名逐字取自 ``FORMS``。
2. 把「字段名」映射到「记录里已经存在的值」（详情 dict / content_json /
   prov_fields 三层取值），并标出 由系统生成 / 是否必填 / 是否缺项。

另保留一个「其他记录信息」分组：详情里有值、但不在该类型字段清单里的
字段（如验收结果、备注、水印识别出的施工内容）也照旧展示 —— 「只搬家
不丢弃」，绝不因为换了渲染方式就丢数据。

配套前端：wechat-miniprogram/miniprogram/pages/work/index.wxml 通用分组渲染。
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from app.services import record_field_spec, record_fields

# 「记录类型 → 表式」的补充别名：生成物 RECORD_TYPE_TO_FORM 未覆盖的类型，
# 在这里指到同一份 FORMS，不复制字段定义。
_EXTRA_TYPE_FORMS: dict[str, str] = {
    "危大": "gdaq_30306_weida",
    "危大工程巡视记录": "gdaq_30306_weida",
    "平行检查": "gd_b_213_pingxing",
    "平行检查记录": "gd_b_213_pingxing",
    "监理通知单": "gd_b_215_tongzhi",
    "安全隐患整改通知": "gdaq_30308_yinhuan",
    "材料台账": "gd_b_219_cailiao",
    "监理日志": "gd_b_220_rizhi",
    "监理月报": "gd_b_221_yuebao",
}

# canonical → 取值候选键（按优先级）。值来源有三层：详情 dict、
# content_json、prov_fields；这里只写「别名」，字段清单仍只有 FORMS 一份。
_ALIASES: dict[str, tuple[str, ...]] = {
    "project_name": ("project_name", "station_project_name", "business_project_name", "system_project_name"),
    "doc_number": ("doc_number", "form_number", "record_no"),
    "date": ("record_date", "station_start_time", "inspection_start_time", "created_at"),
    "time": ("record_date", "inspection_start_time", "created_at"),
    "weekday": ("weekday",),
    "weather": ("weather",),
    "construction_unit": ("construction_unit",),
    "owner_unit": ("owner_unit",),
    "supervision_unit": ("supervision_unit", "supervision_org"),
    "section": ("section", "location", "station_location"),
    "station_process": ("station_process", "process"),
    "start_time": ("station_start_time", "inspection_start_time", "inspection_time_text"),
    "end_time": ("station_end_time", "inspection_end_time"),
    "worker_count": ("worker_count",),
    "equipment": ("equipment",),
    "material_info": ("material_info",),
    "qa_onsite": ("qa_onsite",),
    "self_check": ("self_check",),
    "content": ("station_content", "work_content", "content", "inspection_items"),
    "problems": ("problems", "problem_text", "inspection_remark"),
    "treatment": ("treatment", "handling"),
    "acceptance_type": ("acceptance_type", "acceptance_guide_ref"),
    "acceptance_content": ("acceptance_content", "acceptance_points_text"),
    "self_check_conclusion": ("self_check_conclusion",),
    "supervision_conclusion": ("supervision_conclusion", "acceptance_result", "witness_accept_result"),
    "photo": ("inspection_photos", "witness_photos"),
    "acceptance_participants": ("acceptance_participants",),
    "acceptance_result": ("acceptance_result", "witness_accept_result"),
    "witness_material_name": ("witness_material_name", "material_name"),
    "witness_material_spec": ("witness_material_spec", "material_spec"),
    "witness_quantity": ("witness_quantity", "quantity"),
    "witness_unit": ("witness_unit", "unit"),
    "witness_cert_no": ("witness_cert_no", "cert_no"),
    "inspector": ("inspector", "supervisor", "sampler"),
    "manufacturer": ("manufacturer",),
    "batch_no": ("batch_no",),
    "sampler": ("sampler", "inspector", "supervisor"),
    "test_result": ("test_result",),
    "remark": ("remark", "inspection_remark"),
    "station_conclusion": ("station_conclusion",),
    "acceptance_basis": ("acceptance_basis", "basis"),
    "violation": ("violation",),
    "requirement": ("requirement",),
    "deadline": ("deadline",),
    "attachment": ("attachment",),
    "subject": ("subject",),
    "cc_unit": ("cc_unit",),
    "to_unit": ("to_unit",),
    "hazard_name": ("hazard_name", "hazard_category"),
    "hazard_category": ("hazard_category", "hazard_name"),
    "monitoring": ("monitoring",),
    "rectify": ("rectify",),
    "pm_onsite": ("pm_onsite",),
    "safety_onsite": ("safety_onsite",),
    "special_cert": ("special_cert",),
    "basis": ("acceptance_basis", "basis"),
    "method": ("method",),
    "instrument": ("instrument",),
    "measure_data": ("measure_data",),
    "record": ("record",),
    "conclusion": ("conclusion", "acceptance_result"),
}

# 原表字段名过长（整段巡视内容六项）时，列表里显示短标签，全文放 note，
# 一个字都不丢。键 = 字段名前缀。
_LONG_LABEL_SHORT: dict[str, str] = {
    "巡视内容：": "巡视内容",
}

# 与 doc_quality 的 PLACEHOLDERS 同口径：占位词算缺项，刻意不含「无」，
# 避免把用户明确说的「无问题」当成没填。
_PLACEHOLDERS = frozenset({
    "待补", "待定", "待填写", "待确认", "未知", "不详", "暂无", "未填",
    "n/a", "na", "null", "none", "/", "-", "--", "?", "？",
})

# 生成物里没覆盖到的记录类型，用这些「事实字段」兜底展示，绝不把
# 记录类型/状态本身当缺项去追问（A 层「待定」草稿刻意允许后改类型）。
_FALLBACK_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("施工内容（水印识别）", ("work_content",)),
    ("工程部位", ("section", "location")),
    ("施工单位", ("construction_unit",)),
    ("天气", ("weather",)),
)

# 「其他记录信息」分组：详情里有值但不在此类型字段清单里的遗留字段。
# 只在字段清单渲染启用时追加，保证换渲染方式不丢数据。
# 2026-11-17 用户「这个不是要求的字段吧，怎么会存在」：移除「施工内容（水印识别）」——
# work_content 是水印 OCR 识别值（常混进项目名/单位名），本就不该写成用户可见字段；
# 真实施工内容由「验收部位、工序」等清单内栏目吸收（见下方合并逻辑），数据仍留库里。
# 注意 _FALLBACK_FIELDS 里的同名项保留：那是「待定」等无表式类型的事实兜底。
_EXTRA_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("验收结果", ("acceptance_result",)),
    ("旁站结论", ("station_conclusion",)),
    ("检查备注", ("inspection_remark",)),
    ("备注", ("remark",)),
    ("验收依据", ("acceptance_basis",)),
    ("作业人数", ("worker_count",)),
)


def _text(value: Any) -> str:
    """把任意值压成可展示字符串；列表/字典只取可读摘要，绝不塞 JSON 给用户。

    🔴 2026-11-17 列表/元组改 \\n 拼接：前端 white-space: pre-wrap 自动换行，
    别把多个要点挤成一段；_text 是所有字段值的唯一出口，改这一处全链路生效。
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        parts = [_text(v) for v in value]
        return "\n".join(p for p in parts if p and p not in _PLACEHOLDERS)
    if isinstance(value, Mapping):
        for key in ("text", "value", "name", "label"):
            if value.get(key):
                return _text(value[key])
        return ""
    return str(value)


def _is_placeholder(text: str) -> bool:
    low = text.strip().lower()
    return not low or low in _PLACEHOLDERS or low in {"未填写", "未填写（可在编辑记录中补充）"}


# 2026-11-16 用户口径「识别的内容只保留到思考里，不需要写出来」：
# 分组建档在没有识别提示时，_split_content() 会把这类系统占位草稿写进
# work_content（如「验收（由1张现场照片自动归类，待补全内容）」）。它不是
# 用户口述/水印读出的工序名，不该出现在正式记录的字段值里。
_AUTO_DRAFT_MARKERS = ("自动归类", "自动分组", "待补全内容", "待确认归类")
_AUTO_DRAFT_PAREN = re.compile(
    r"[（(]?由\s*\d*\s*张?现场照片自动(?:归类|分组)[^）)]*[）)]?"
    r"|[（(]?待(?:补全内容|确认归类|补充类型与内容)[^）)]*[）)]?"
)
_TYPE_WORDS = frozenset({"巡视", "旁站", "验收", "见证", "平行检验", "待定", "巡查"})


def _strip_auto_draft(text: Any) -> str:
    """去掉系统自动归类占位草稿；真实工序名/部位原样保留，只剩类型词则当空。

    展示层过滤，不改库：旧记录里已写入的占位文本保留在数据中，只是不展示，
    符合「只搬家不丢弃」；新记录后续补全真实工序名时也不受影响。
    """
    s = str(text or "").strip()
    if not any(marker in s for marker in _AUTO_DRAFT_MARKERS):
        return s
    s = _AUTO_DRAFT_PAREN.sub("", s).strip(" ·、，,;；（）()")
    return "" if not s or s in _TYPE_WORDS else s


def _lookup(
    keys: tuple[str, ...],
    detail: Mapping[str, Any],
    cj: Mapping[str, Any],
    prov: Mapping[str, Any],
) -> str:
    for key in keys:
        for source in (detail, cj, prov):
            if not isinstance(source, Mapping) or key not in source:
                continue
            # 自动归类占位草稿不算有效值，继续找下一个候选键/数据源
            text = _strip_auto_draft(_text(source[key]))
            if text and not _is_placeholder(text):
                return text
    return ""


def _value_keys(field: Mapping[str, Any]) -> tuple[str, ...]:
    """取值键优先级：canonical 别名 > 工具参数名(arg) > 展示名。

    arg 是建档工具的参数名，未必等于详情字段（如旁站「检查内容」的
    arg=work_content，但详情真值是 station_content），所以别名优先。
    """
    canonical = str(field.get("canonical") or "")
    keys: list[str] = list(_ALIASES.get(canonical, ()))
    for candidate in (
        field.get("arg"), canonical, field.get("key"),
        field.get("raw_label"), field.get("label"),
    ):
        if candidate and str(candidate) not in keys:
            keys.append(str(candidate))
    return tuple(keys)


def _shorten_label(label: str) -> tuple[str, str]:
    """返回 (列表标签, 全文说明)。超长字段名短化展示，全文保留在 note。"""
    clean = " ".join(str(label or "").split())
    if not clean:
        return "字段", ""
    for prefix, short in _LONG_LABEL_SHORT.items():
        if clean.startswith(prefix):
            return short, clean
    if len(clean) <= 34:
        return clean, ""
    return clean[:34] + "…", clean


def _format_inspection_items(value: Any) -> Any:
    """把字段清单里「（1.… 2.…）」的整段检查项拆成逐行 ① ② ③。

    2026-11-17 用户截图：详情页巡视内容仍是一整段「1. 2. 3. 4. 5. 6.其他」。
    只改展示形态、不改字段真源，六个条目一个不少（含「其他」），也不截断。
    只认「括号包起来 + 从 1 连续编号」的整段清单，用户自己填的内容原样保留。
    """
    s = str(value or "").strip()
    if len(s) < 4 or s[0] not in "（(" or s[-1] not in "）)":
        return value
    core = s[1:-1].strip()
    nums = [int(n) for n in re.findall(r"(?:^|\s)(\d+)\.\s*", core)]
    if len(nums) < 2 or nums != list(range(1, len(nums) + 1)):
        return value
    items = [part.strip() for part in re.split(r"(?:^|\s)\d+\.\s*", core) if part.strip()]
    if len(items) != len(nums):
        return value
    return "\n".join(
        f"{chr(0x2460 + i)} {item}" if i < 20 else f"({i + 1}) {item}"
        for i, item in enumerate(items)
    )


def build_field_sections(
    record_type: str,
    detail: Mapping[str, Any] | None = None,
    content_json: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """按 xlsx 字段清单生成详情页分组视图。

    返回 ``[{"title": 分组名, "fields": [{label, value, note, required, auto,
    kind, missing, display_value}]}]``；无对应表式时返回兜底分组（可能为空列表）。
    """
    detail = detail if isinstance(detail, Mapping) else {}
    cj = content_json if isinstance(content_json, Mapping) else {}
    if not cj and isinstance(detail.get("content_json"), Mapping):
        cj = detail["content_json"]
    prov = cj.get("prov_fields") if isinstance(cj.get("prov_fields"), Mapping) else {}
    if not prov and isinstance(detail.get("prov_fields"), Mapping):
        prov = detail["prov_fields"]

    rtype = str(record_type or "").strip()
    # 旧记录里模型写过「按系统当前时间自动记录」这类说明文字，详情页不能原样
    # 显示；按口径把系统带出栏位的说明值剔掉，真实值不动。
    if rtype:
        detail = record_fields.strip_system_placeholders(dict(detail), rtype)
        cj = record_fields.strip_system_placeholders(dict(cj), rtype)
        prov = record_fields.strip_system_placeholders(dict(prov), rtype)
    form_code = (
        record_field_spec.RECORD_TYPE_TO_FORM.get(rtype)
        or _EXTRA_TYPE_FORMS.get(rtype)
    )
    form = record_field_spec.FORMS.get(form_code) if form_code else None

    sections: list[dict[str, Any]] = []
    used_labels: set[str] = set()

    if form:
        by_title: dict[str, list[dict[str, Any]]] = {}
        for field in form.get("fields", []):
            label = str(field.get("raw_label") or field.get("label") or "").strip()
            if not label:
                continue
            short, note = _shorten_label(label)
            used_labels.add(short)
            kind = str(field.get("kind") or "ask")
            auto = bool(field.get("auto"))
            required = bool(field.get("required"))
            value = ""
            if kind == "signoff":
                # 签章由签章服务另行处理，详情只提示状态，不算缺项。
                value = "待签章"
            else:
                keys = _value_keys(field)
                canonical = str(field.get("canonical") or "")
                if canonical == "content" and auto:
                    # 巡视内容等「由系统生成」的固定检查项：始终展示字段清单里的
                    # 预印原文（GD-B-214 六项），不被候选正文、水印 work_content
                    # 或 fields.content 覆盖（2026-12-12 用户截图确认口径）。
                    value = note or label
                    value = value.split("：", 1)[-1].strip() if "：" in value else value
                    value = _format_inspection_items(value)
                    note = ""
                else:
                    value = _lookup(keys, detail, cj, prov)
                if canonical == "photo":
                    # 举牌验收照片：列表是图片 URL，展示张数即可，缩略图在
                    # 下方「影像资料」区块，不要把一串 URL 塞进字段值。
                    photos = detail.get("inspection_photos") or detail.get("witness_photos") or []
                    count = len(photos) if isinstance(photos, (list, tuple)) else 0
                    value = f"已附 {count} 张（见影像资料）" if count else ""
                elif canonical == "doc_number" and not value and detail.get("id"):
                    value = f"#{detail['id']}"  # 编号＝系统生成，用记录号带出
                elif canonical == "date" and len(value) > 10:
                    value = value[:10]
                elif canonical in ("start_time", "end_time") and "T" in value:
                    value = value.replace("T", " ")[:16]
            if "验收部位、工序" in label:
                # 用户字段清单里验收记录没有「工作内容」这一栏：水印识别出的
                # 工序名（原截图被塞进「工作内容」）应搬到本栏，和部位合并，
                # 不再另起一个清单外的栏目。
                # 🔴 2026-12-10 修正：work_content 是「部位+隐蔽验收：①②③…」
                # 整段口语时（部位已含在开头），剩余部分是验收内容/结论而非
                # 工序名——此时不合并，否则整段话污染部位栏。
                # 判定：section 已是 work_content 前缀（或互换包含）＝部位已带出，
                # work_content 属内容，交给验收内容栏。
                process = _lookup(("work_content",), detail, cj, prov)
                _sec = str(value or "").strip()
                _proc = str(process or "").strip()
                _overlap = bool(
                    _proc and _sec
                    and (_proc.startswith(_sec) or _sec.startswith(_proc))
                )
                if process and process not in value and not _overlap:
                    value = " · ".join(p for p in (value, process) if p)
            if (str(field.get("canonical") or "") == "acceptance_content"
                    and not _text(detail.get("acceptance_content"))
                    and _text(detail.get("acceptance_points_text"))):
                # 分组建档带出的要点草案还没确认，标清状态，别冒充正式验收内容。
                note = "\n".join(p for p in (note, "要点待确认，确认后写入正式记录") if p)
            missing = bool(required and not auto and kind != "signoff" and _is_placeholder(value))
            by_title.setdefault(str(field.get("section") or "基本信息"), []).append({
                "label": short,
                "value": value,
                "note": note,
                "required": required,
                "auto": auto,
                "kind": kind,
                "missing": missing,
                # 由系统生成的字段空着时不标「未填写」红字（用户补不了），
                # 只有需要人工录入的必填项才提示「未填写」。
                "display_value": value if not _is_placeholder(value) else ("未填写" if (required and not auto) else "-"),
            })
        sections = [
            {"title": title, "fields": fields}
            for title, fields in by_title.items() if fields
        ]
    else:
        fields = []
        for label, keys in _FALLBACK_FIELDS:
            value = _lookup(keys, detail, cj, prov)
            if value:
                fields.append({
                    "label": label, "value": value, "note": "",
                    "required": False, "auto": False, "kind": "ask",
                    "missing": False, "display_value": value,
                })
        if fields:
            sections = [{"title": "记录信息", "fields": fields}]

    # 换渲染方式不丢数据：详情里有值、但不在此类型字段清单里的遗留字段。
    used_values = [
        item["value"] for sec in sections for item in sec["fields"] if item["value"]
    ]
    extras = []
    for label, keys in _EXTRA_FIELDS:
        if label in used_labels:
            continue
        value = _lookup(keys, detail, cj, prov)
        # 值已被清单里的某个字段吸收（如工序名并入「验收部位、工序」）就不重复
        if not value or value == "待签章" or any(value in used for used in used_values):
            continue
        used_values.append(value)
        extras.append({
            "label": label, "value": value, "note": "",
            "required": False, "auto": False, "kind": "ask",
            "missing": False, "display_value": value,
        })
    if extras:
        sections.append({"title": "其他记录信息", "fields": extras})
    return sections
