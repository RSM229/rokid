"""穗建通数据采集 SUP-002/003/005/006/007/012 映射器（批量）。

来源：2026-11-26 从数据开放平台实时拉取的 43 篇接口文档（新目录）
    SUP-002 旁站     POST /tenantgz/e-api/ods/push/supervision/supervisor_station
    SUP-003 平行检验 POST /tenantgz/e-api/ods/push/supervision/supervisor_parallel_inspect
    SUP-005 验收     POST /tenantgz/e-api/ods/push/supervision/supervisor_acceptance
    SUP-006 日志     POST /tenantgz/e-api/ods/push/supervision/supervisor_daily_log
    SUP-007 月报     POST /tenantgz/e-api/ods/push/supervision/supervisor_monthly_report
    SUP-012 材料台账 POST /tenantgz/e-api/ods/push/supervision/supervisor_material_ledger

    SUP-021 见证取样在新目录中无对应接口，已下线；map_sup021 仅保留为
    历史数据参考，不再由推送入口调用。

职责边界（与 SUP-001 一致，刻意收窄）：
- 纯函数：监理通记录 dict → 穗建通请求体；不碰 DB、不发 HTTP。
- 必填缺失抛 MissingRequiredError，绝不静默填占位值污染数据中台。
- 可选字段监理通有对应来源才带，空串/None 一律不带。
- 时间/状态/是否类字段沿用 szcj_sup001_mapper 的归一函数，两处口径不漂移。

字段来源（监理通 WorkRecord 公共列 + content_json 扩展列）：
- 旁站：station_* 列；平行检验：acceptance_basis/work_content 等；验收：acceptance_*
- 日志/月报：generated_doc 关联表单值（doc_number 等）在 content_json 兜底取
- 材料：gd_b_219_cailiao 字段族；见证：witness_* 列
取值顺序统一为「专用列 → content_json → None」，调用方传入的已规范化 dict。
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable

from app.services.szcj_sup001_mapper import (
    MissingRequiredError,
    _DEFAULT_STATUS,
    _STATUS_MAP,
    _fmt_date,
    _fmt_datetime,
    _fmt_time,
)
from app.services.szcj_field_converters import fmt_datetime_ms as _fmt_datetime_ms

# 通用必填：所有接口都要求的骨架（各 map_* 再补各自的业务必填）
_COMMON_REQUIRED = ("id", "projectCode", "status", "createdTime", "updatedTime")

# 记录人姓名：002/003/012/021 必填（005/006/007 无 userName 必填项）
_NAME_REQUIRED = ("002", "003", "012", "021")


def _clean_str(value: Any) -> str:
    return str(value or "").strip()


def _opt_str(value: Any) -> str | None:
    """可选字符串：有值才带。空串/None → 不带（避免用 "" 冒充「无」）。"""
    text = str(value or "").strip()
    return text or None


def _opt_num(value: Any) -> int | float | None:
    """可选数值：能转数值才带，转不了不带（原文照抄必炸类型校验）。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        text = str(value).strip()
        return int(text) if text.isdigit() else float(text)
    except ValueError:
        return None


def _photos(urls: list[str] | None, public_file_url: Callable[[str], str] | None) -> list[str]:
    """照片列表：允许钩子把本地路径转公网 URL；过滤空值与非字符串。"""
    result = [u for u in (urls or []) if isinstance(u, str) and u.strip()]
    if public_file_url is not None:
        result = [public_file_url(u) for u in result]
    return [u for u in result if isinstance(u, str) and u.strip()]


def _emit(payload: dict[str, Any]) -> dict[str, Any]:
    """去掉值缺失的键：None/空串/空列表都不带（必填项已在各自 map_* 里保证）。"""
    return {k: v for k, v in payload.items() if v not in (None, "", [])}


def _check_required(payload: dict[str, Any], fields: tuple[str, ...], code: str) -> None:
    missing = [f for f in fields if payload.get(f) in (None, "", [])]
    if missing:
        raise MissingRequiredError(missing, code)


def _status_of(record: dict[str, Any]) -> int:
    return _STATUS_MAP.get(str(record.get("status") or ""), _DEFAULT_STATUS)


def _cj(record: dict[str, Any], canonical: str) -> Any:
    """content_json 扩展字段取值（dict 或已摊平的 key 都兼容）。"""
    cj = record.get("content_json") or {}
    if isinstance(cj, dict):
        return cj.get(canonical)
    return None


# ---------------------------------------------------------------------------
# SUP-002 旁站记录
# ---------------------------------------------------------------------------

def map_sup002(
    record: dict[str, Any],
    *,
    project_code: str,
    user_name: str,
    user_code: str | None = None,
    update_code: str | None = None,
    photo_urls: list[str],
    created_time: Any,
    updated_time: Any,
    user_id: str | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """旁站记录（SUPERVISOR_STATION）。

    record 键名沿用 WorkRecord：id, station_process, station_location, section,
    construction_unit(经 content_json), inspection_start_time/station_start_time,
    work_content, problems, treatment, weather, status, content_json。
    """
    rid = record.get("id")
    start = record.get("station_start_time") or record.get("inspection_start_time")
    end = record.get("station_end_time") or record.get("inspection_end_time")
    payload: dict[str, Any] = {
        "id": int(rid) if rid is not None else None,
        "stationNo": _opt_str(record.get("doc_number") or _cj(record, "doc_number")),
        "stationRecordCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "userId": _opt_str(user_id),
        "userName": _clean_str(user_name),
        "userCode": _opt_str(user_code),
        # 关键部位/工序：GD-B-212 的 section(关键部位) + station_process(关键工序) 拼合
        "keyPart": _clean_str(
            " ".join(x for x in (
                _opt_str(record.get("section")), _opt_str(record.get("station_process")),
            ) if x)
        ),
        "supervisionLocation": _opt_str(record.get("station_location")),
        "constructionUnit": _opt_str(record.get("construction_unit") or _cj(record, "construction_unit")),
        "startTime": _fmt_datetime(start) or None,
        "endTime": _opt_str(_fmt_datetime(end)),
        "constructionDesc": _clean_str(
            record.get("station_content") or record.get("work_content") or ""
        ),
        "qualityCheck": _opt_str(record.get("station_supervision_status")),
        "safetyCheck": _opt_str(_cj(record, "qa_onsite")),
        "siteConditions": _opt_str(_cj(record, "worker_count")),
        "issuesFound": _opt_str(record.get("problems")),
        "handlingMeasures": _opt_str(record.get("treatment")),
        "remark": _opt_str(record.get("remark")),
        "weather": _opt_str(record.get("weather")),
        "photoUrls": _photos(photo_urls, public_file_url),
        "status": _status_of(record),
        "createdTime": _fmt_datetime(created_time),
        "updatedTime": _fmt_datetime(updated_time),
    }
    payload = _emit(payload)
    _check_required(payload, _COMMON_REQUIRED + (
        "userName", "keyPart", "startTime", "constructionDesc", "photoUrls",
    ), "002")
    return payload


# ---------------------------------------------------------------------------
# SUP-003 平行检验
# ---------------------------------------------------------------------------

def map_sup003(
    record: dict[str, Any],
    *,
    project_code: str,
    user_name: str,
    user_code: str | None = None,
    update_code: str | None = None,
    photo_urls: list[str],
    created_time: Any,
    updated_time: Any,
    user_id: str | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """平行检验（SUPERVISOR_PARALLEL_INSPECT）。record_type=验收(gd_b_213)记录。"""
    rid = record.get("id")
    result = record.get("acceptance_result") or _cj(record, "conclusion")
    payload: dict[str, Any] = {
        "id": int(rid) if rid is not None else None,
        "inspectNo": _opt_str(record.get("doc_number") or _cj(record, "doc_number")),
        "inspectCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "userId": _opt_str(user_id),
        "userName": _clean_str(user_name),
        "userCode": _opt_str(user_code),
        "inspectDate": _fmt_date(record.get("record_date") or _cj(record, "time")),
        "inspectPart": _clean_str(record.get("section")),
        "constructionUnit": _opt_str(record.get("construction_unit") or _cj(record, "construction_unit")),
        "inspectBasis": _opt_str(record.get("acceptance_basis") or _cj(record, "basis")),
        "inspectMethod": _opt_str(_cj(record, "method")),
        "inspectEquipment": _opt_str(_cj(record, "instrument")),
        "inspectItem": _opt_str(_cj(record, "acceptance_content")),
        "inspectionData": _opt_str(_cj(record, "measure_data")),
        # 合格/是=1，不合格/否=0；未见值不带（宁缺勿错）
        "inspectResult": _yn_result(result),
        "inspectRecord": _opt_str(record.get("work_content") or _cj(record, "record")),
        "inspectConclusion": _opt_str(_cj(record, "conclusion")),
        "handlingRecord": _opt_str(record.get("treatment") or _cj(record, "handling")),
        "photoUrls": _photos(photo_urls, public_file_url),
        "status": _status_of(record),
        "createdTime": _fmt_datetime(created_time),
        "updatedTime": _fmt_datetime(updated_time),
    }
    payload = _emit(payload)
    _check_required(payload, _COMMON_REQUIRED + (
        "userName", "inspectDate", "inspectPart", "photoUrls",
    ), "003")
    return payload


def _yn_result(value: Any) -> int | None:
    """结论类（合格/不合格）→ 1/0。"""
    if value is None or value == "":
        return None
    text = str(value).strip()
    if "不合格" in text:
        return 0
    if "合格" in text:
        return 1
    return None


def _norm_month(value: Any) -> str:
    """月份归一：``2026-11`` / ``2026年11月`` / ``2026/11`` → ``2026-11``。

    其他格式（无法归一）返回空串，交由调用方从 record_date 推导。
    """
    text = _clean_str(value)
    if not text:
        return ""
    m = re.match(r"^(\d{4})\s*[-/年\.]\s*(\d{1,2})", text)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    return ""


# ---------------------------------------------------------------------------
# SUP-005 验收记录
# ---------------------------------------------------------------------------

def map_sup005(
    record: dict[str, Any],
    *,
    project_code: str,
    user_code: str | None = None,
    update_code: str | None = None,
    photo_urls: list[str],
    created_time: Any,
    updated_time: Any,
    acceptance_type: str,
    organizer_name: str | None = None,
    participants: str | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """验收记录（SUPERVISOR_ACCEPTANCE）。record_type=验收（GD-B-YS）。

    acceptanceType 是穗建通枚举（6.2），监理通的 acceptance_guide_ref/表单值
    直接透传，联调时对不上的由调用方归一——mapper 不猜枚举。
    """
    rid = record.get("id")
    payload: dict[str, Any] = {
        "id": int(rid) if rid is not None else None,
        "projectCode": _clean_str(project_code),
        "acceptanceType": _clean_str(acceptance_type),
        "acceptanceNo": _opt_str(record.get("doc_number") or _cj(record, "doc_number")),
        "acceptanceCode": _opt_str(update_code),  # 更新时必填，首推不传
        "acceptanceDate": _fmt_date(record.get("record_date") or _cj(record, "date")),
        "organizerName": _opt_str(organizer_name),
        "organizerUserCode": _opt_str(user_code),
        "participants": _opt_str(participants or record.get("acceptance_participants")),
        "acceptanceContent": _opt_str(
            record.get("work_content") or _cj(record, "acceptance_content")
        ),
        "qualityStatus": _opt_str(record.get("acceptance_result")),
        "conclusion": _yn_result(record.get("acceptance_result")),
        "issues": _opt_str(record.get("problems")),
        "rectificationRequirements": _opt_str(record.get("treatment")),
        "photoUrls": _photos(photo_urls, public_file_url),
        "status": _status_of(record),
        "createdTime": _fmt_datetime(created_time),
        "updatedTime": _fmt_datetime(updated_time),
    }
    payload = _emit(payload)
    _check_required(payload, _COMMON_REQUIRED + ("acceptanceType", "acceptanceDate"), "005")
    return payload


# ---------------------------------------------------------------------------
# SUP-006 监理日志
# ---------------------------------------------------------------------------

def map_sup006(
    record: dict[str, Any],
    *,
    project_code: str,
    project_name: str,
    user_name: str | None = None,
    user_code: str | None = None,
    update_code: str | None = None,
    created_time: Any,
    updated_time: Any,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """监理日志（SUPERVISOR_DAILY_LOG）。GD-B-220 表单值在 content_json。

    状态映射注意：006 的枚举是 1-生成中 2-预览中 3-已归档，与通用 1/2/3 语义
    错位（草稿→生成中、已提交→预览中、已归档→已归档），数值上仍复用 _STATUS_MAP。
    """
    rid = record.get("id")
    weather = record.get("weather") or _cj(record, "weather")
    payload: dict[str, Any] = {
        "id": int(rid) if rid is not None else None,
        "logNo": _opt_str(record.get("doc_number") or _cj(record, "doc_number")),
        "dailyLogCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectName": _clean_str(project_name),
        "projectCode": _clean_str(project_code),
        "logUserCode": _opt_str(user_code),
        "logUserName": _opt_str(user_name),
        "logDate": _fmt_date(record.get("record_date") or _cj(record, "date")),
        "temperatureHigh": _opt_num(_cj(record, "temperature_high") or _cj(record, "temp_high")),
        "temperatureLow": _opt_num(_cj(record, "temperature_low") or _cj(record, "temp_low")),
        "weatherMorning": _opt_str(weather),
        "constructionLocation": _opt_str(record.get("section")),
        "constructionContent": _opt_str(
            _cj(record, "construction_progress") or record.get("work_content")
        ),
        "supervisionPersonnel": _opt_str(_cj(record, "supervision_section")),
        "constructionProgress": _opt_str(_cj(record, "construction_progress")),
        "patrolStatus": _opt_str(_cj(record, "supervision_section")),
        "foundProblems": _opt_str(record.get("problems") or _cj(record, "problems_section")),
        "handlingStatus": _opt_str(record.get("treatment")),
        "relatedMeetings": _opt_str(_cj(record, "other_section")),
        "relatedOtherMatters": _opt_str(record.get("remark") or _cj(record, "other_section")),
        "logImages": _photos(photo_urls, public_file_url),
        "status": _status_of(record),
        "createdTime": _fmt_datetime(created_time),
        "updatedTime": _fmt_datetime(updated_time),
    }
    payload = _emit(payload)
    _check_required(payload, _COMMON_REQUIRED + ("projectName", "logDate"), "006")
    return payload


# ---------------------------------------------------------------------------
# SUP-007 监理月报
# ---------------------------------------------------------------------------

def map_sup007(
    record: dict[str, Any],
    *,
    project_code: str,
    project_name: str,
    user_name: str | None = None,
    user_code: str | None = None,
    update_code: str | None = None,
    report_month: str,
    created_time: Any,
    updated_time: Any,
    compiler: str | None = None,
    reviewer: str | None = None,
    attachment_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """监理月报（SUPERVISOR_MONTHLY_REPORT）。GD-B-221 表单值在 content_json。

    reportMonth 必填 yyyy-MM：优先显式传（报告期），否则从 record_date 推。
    「2026年11月」中文周期标签也能解析（period_report_service 的 period_label）。
    """
    rid = record.get("id")
    month = _norm_month(report_month) or _fmt_date(record.get("record_date"))[:7]
    payload: dict[str, Any] = {
        "id": int(rid) if rid is not None else None,
        "reportNo": _opt_str(record.get("doc_number") or _cj(record, "doc_number")),
        "monthlyReportCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "projectName": _clean_str(project_name),
        "compileUserCode": _opt_str(user_code),
        "compileUserName": _opt_str(user_name),
        "reportMonth": month,
        "projectOverview": _opt_str(_cj(record, "project_overview")),
        "progressDesc": _opt_str(
            _cj(record, "progress_plan") or _cj(record, "progress_deviation")
        ),
        "qualityDesc": _opt_str(
            _cj(record, "quality_material") or _cj(record, "quality_acceptance")
            or _cj(record, "quality_issues")
        ),
        "safetyDesc": _opt_str(
            _cj(record, "safety_stats") or _cj(record, "safety_critical")
        ),
        "supervisionWork": _opt_str(_cj(record, "work_stats")),
        "issueAndMeasures": _opt_str(_cj(record, "quality_issues")),
        "nextPlan": _opt_str(_cj(record, "next_focus")),
        "attachmentUrls": _photos(attachment_urls, public_file_url),
        "compiler": _opt_str(compiler or _cj(record, "chief_supervisor")),
        "compileDate": _opt_str(_fmt_date(_cj(record, "submit_date") or record.get("record_date"))),
        "status": _status_of(record),
        "createdTime": _fmt_datetime(created_time),
        "updatedTime": _fmt_datetime(updated_time),
    }
    payload = _emit(payload)
    _check_required(payload, _COMMON_REQUIRED + ("projectName", "reportMonth"), "007")
    return payload


# ---------------------------------------------------------------------------
# SUP-012 工程材料/构配件/设备管理台账（SUPERVISOR_MATERIAL_LEDGER）
# ---------------------------------------------------------------------------
# 平台已从「进场验收检查」改为行级台账模型，只认下列字段；旧的
# materialName/checkDate/checkResult/checkerId/photoUrls/status/createdTime 等
# 一律不再发送（发了也可能被严格校验拒绝）。

_LEDGER_CATEGORY_MAP = {
    "材料": "MATERIAL", "构配件": "COMPONENT", "设备": "EQUIPMENT",
}
_LEDGER_CATEGORIES = {"MATERIAL", "COMPONENT", "EQUIPMENT"}


def _ledger_category(value: Any) -> str:
    """台账类别归一：平台枚举 / 中文 材料·构配件·设备 都接受。

    本地 GD-B-219 模板标题含「材料/构配件/设备」但表格无类别列；本地见证
    记录本质是材料取样，调用方不指定时按 MATERIAL 处理（明确口径，不是猜字段）。
    """
    text = str(value or "").strip()
    if not text:
        return "MATERIAL"
    upper = text.upper()
    if upper in _LEDGER_CATEGORIES:
        return upper
    for zh, en in _LEDGER_CATEGORY_MAP.items():
        if zh in text:
            return en
    raise MissingRequiredError(
        [f"ledgerCategory 无法识别：{text}（应为 MATERIAL/COMPONENT/EQUIPMENT 或 材料/构配件/设备）"],
        "012",
    )


def _seq_no(value: Any) -> int:
    """台账序号：判重字段，同一项目内同类别唯一；不编造。"""
    if value is None or isinstance(value, bool) or value == "":
        raise MissingRequiredError(
            ["seqNo（台账序号，请在表单/扩展字段中填写）"], "012"
        )
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    try:
        number = float(text)
    except ValueError:
        raise MissingRequiredError([f"seqNo 不是整数：{text}"], "012") from None
    if number.is_integer():
        return int(number)
    raise MissingRequiredError([f"seqNo 不是整数：{text}"], "012")


def map_sup012(
    record: dict[str, Any],
    *,
    project_code: str,
    project_name: str | None = None,
    ledger_category: str | None = None,
    seq_no: int | str | None = None,
    register_user_code: str | None = None,
    register_user_name: str | None = None,
    user_code: str | None = None,
    user_name: str | None = None,
    update_code: str | None = None,
) -> dict[str, Any]:
    """材料台账（SUPERVISOR_MATERIAL_LEDGER），GD-B-219 / 见证记录。

    平台必填：`ledgerCategory` / `seqNo` / `registerUserCode` / `registerUserName`
    （外加 id / projectCode）。来源优先级：显式入参 → 记录专用列 → content_json。
    - `ledgerCategory`：未指定时按 MATERIAL（本地见证=材料取样）。
    - `seqNo`：必须由表单或扩展字段提供；平台按「项目+类别+序号」判重。
    - 登记人：优先显式入参，未指定时退回记录创建人（router 传 user_code/user_name）。
    """
    rid = record.get("id")
    quantity = record.get("witness_quantity") or _cj(record, "quantity")
    unit = record.get("witness_unit") or _cj(record, "unit") or ""
    quantity_text = str(quantity).strip() if quantity not in (None, "") else ""
    if quantity_text and unit:
        quantity_text = f"{quantity_text}{unit}"

    category = _ledger_category(
        ledger_category
        or record.get("ledger_category")
        or _cj(record, "ledger_category")
        or _cj(record, "category")
    )
    number = _seq_no(
        seq_no
        if seq_no not in (None, "")
        else (record.get("seq_no") or _cj(record, "seq_no") or _cj(record, "序号"))
    )
    reg_code = _clean_str(
        register_user_code or user_code or _cj(record, "register_user_code")
    )
    reg_name = _clean_str(
        register_user_name or user_name or _cj(record, "register_user_name")
    )

    payload: dict[str, Any] = {
        # 平台文档 id 为 String（源端主键）；按文档发字符串，避免严格校验拒收
        "id": str(rid) if rid is not None else None,
        "ledgerCode": _opt_str(update_code),  # 更新时必填，首推不传
        "ledgerCategory": category,
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "seqNo": number,
        "itemName": _opt_str(
            record.get("witness_material_name")
            or _cj(record, "material_name")
            or _cj(record, "item_name")
        ),
        "specModel": _opt_str(
            record.get("witness_material_spec") or _cj(record, "material_spec")
        ),
        "quantity": _opt_str(quantity_text),
        "manufacturerBrand": _opt_str(
            _cj(record, "manufacturer") or _cj(record, "brand")
        ),
        "entryDate": _fmt_date(
            record.get("record_date") or _cj(record, "entry_date") or _cj(record, "date")
        ),
        "usagePart": _opt_str(_cj(record, "use_part") or record.get("section")),
        "samplingDate": _fmt_date(
            _cj(record, "sample_date") or _cj(record, "sampling_date")
        ),
        "testResult": _opt_str(_cj(record, "test_result") or _cj(record, "detect_result")),
        "entryAcceptanceConclusion": _opt_str(
            _cj(record, "entry_acceptance_conclusion")
            or _cj(record, "acceptance_result")
            or record.get("witness_accept_result")
        ),
        "acceptanceDate": _fmt_date(_cj(record, "acceptance_date")),
        "registerUserCode": _opt_str(reg_code),
        "registerUserName": _opt_str(reg_name),
    }
    payload = _emit(payload)
    _check_required(
        payload,
        ("id", "ledgerCategory", "projectCode", "seqNo", "registerUserCode", "registerUserName"),
        "012",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-013 / SUP-014 安全隐患链（HAZARD_RECORD / RECTIFY_NOTICE）
# ---------------------------------------------------------------------------
# 隐患记录是「多方协同填报」：监理方只推本方字段（排查人、隐患描述、依据、
# 整改要求、id 定位），施工方回写整改状态由对方应用合并，本方不覆盖。
# 整改通知是「监理通单来源」，一次登记整张通知单。

# 本地 Hazard.risk_category（AI 识别大类）→ 平台 hazardType 枚举。
# 只做明确同义的映射；识别不出就不传（平台对隐患记录 hazardType 非必填），
# 质量问题记录要求 hazardType，缺失时由调用方在表单里显式指定。
_HAZARD_TYPE_MAP = {
    "临边防护": "临边防护", "洞口防护": "洞口防护", "高空作业": "高空作业",
    "高处坠落": "高空作业", "脚手架": "脚手架", "模板支撑": "模板支撑",
    "模板工程": "模板支撑", "临时用电": "临时用电", "起重吊装": "起重吊装",
    "机械设备": "机械设备", "消防防火": "消防防火", "消防": "消防防火",
    "基坑工程": "基坑工程", "有限空间": "有限空间", "动火作业": "动火作业",
    "文明施工": "文明施工", "个人防护用品": "个人防护用品",
    "物料堆放": "物料堆放", "特种设备": "特种设备", "施工机具": "施工机具",
    "安全管理": "安全管理", "围挡及现场设施": "围挡及现场设施",
    "边坡防护": "边坡防护",
}
_HAZARD_LEVEL_MAP = {"": "", "一般": "一般", "一般隐患": "一般", "较大": "较大", "重大": "重大"}

# Hazard.status（本地中文）→ 平台 rectifyStatus（待整改/整改中/已整改）
_RECTIFY_STATUS_MAP = {
    "已提报": "待整改", "已通知整改": "待整改", "待复查": "整改中",
    "整改中": "整改中", "驳回整改": "整改中", "已闭环": "已整改",
}
_RECTIFY_STATUSES = {"待整改", "整改中", "已整改"}

# QualityHazard.rectify_status（本地中文）→ 平台 rectifyStatus（同口径中文枚举）。
# 不能复用 _RECTIFY_STATUS_MAP：那张表的键是 Hazard.status（已提报/待复查/已闭环），
# 「待整改」不在源侧，复用会把待整改记录判成缺状态。
_QUALITY_RECTIFY_STATUS_MAP = {
    "待整改": "待整改",
    "整改中": "整改中",
    "驳回整改": "整改中",
    "已整改": "已整改",
}

# 监理单位填报方（recordParty 2=监理单位）：隐患记录按「项目+填报方+隐患编号」
# 判重，监理方一直是 2，不能让本地数据落在施工总包（0）那一侧。
RECORD_PARTY_SUPERVISION = 2


def _hazard_type(value: Any) -> str | None:
    text = _clean_str(value)
    if not text:
        return None
    return _HAZARD_TYPE_MAP.get(text, text)


def _hazard_level(value: Any) -> str | None:
    text = _clean_str(value)
    return _HAZARD_LEVEL_MAP.get(text) or None


def _problem_clauses(record: dict[str, Any]) -> list[str]:
    """隐患依据条款：content_json.regulation_refs 或 matched_regulations。

    matched_regulations 是 hazard.py 落库的 [{"title","content_snippet"}]，
    拼成「标题：摘要」；两种来源都空则返回空列表（平台接受 []）。
    """
    refs = _cj(record, "regulation_refs")
    if isinstance(refs, (list, tuple)) and refs:
        return [str(r).strip() for r in refs if str(r or "").strip()]
    matched = _cj(record, "matched_regulations")
    if isinstance(matched, (list, tuple)):
        out: list[str] = []
        for item in matched:
            if not isinstance(item, dict):
                continue
            title = _clean_str(item.get("title"))
            snippet = _clean_str(item.get("content_snippet"))
            if title:
                out.append(f"{title}：{snippet}" if snippet else title)
        return out
    return []


def _csv_urls(urls: list[str] | None, public_file_url: Callable[[str], str] | None) -> str | None:
    """文件字段平台口径：英文逗号拼接成一个字符串（不是 JSON 数组）。"""
    items = _photos(urls, public_file_url)
    return ",".join(items) if items else None


def map_sup013(
    record: dict[str, Any],
    *,
    project_code: str,
    enterprise_code: str,
    officer_user_code: str,
    officer_user_name: str,
    project_name: str | None = None,
    update_code: str | None = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
    created_time: Any = None,
    updated_time: Any = None,
) -> dict[str, Any]:
    """安全隐患记录（HAZARD_RECORD），GDAQ2030204 / Hazard 模型。

    平台必填：`id` / `projectCode` / `enterpriseCode` / `officerUserName`
    （`officerUserCode` 为本方字段，成对传；首推实测仍建议带齐）。
    - `enterpriseCode` 由 router 从参建信息取本监理单位编码，不在本函数猜。
    - `hazardNo`：取 content_json 或由调用方算好的编号（平台用于判重，不编造）。
    - `rectifyStatus` 只映射本方登记的阶段，施工方回写不覆盖。
    """
    rid = record.get("id")
    hazard_no = _opt_str(record.get("hazard_no") or _cj(record, "hazard_no")
                         or _cj(record, "doc_number"))
    status = _RECTIFY_STATUS_MAP.get(str(record.get("status") or "").strip())
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "hazardCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "enterpriseCode": _clean_str(enterprise_code),
        "officerUserCode": _opt_str(officer_user_code),
        "officerUserName": _opt_str(officer_user_name),
        "recordParty": RECORD_PARTY_SUPERVISION,
        "hazardDate": _fmt_date(record.get("record_date") or _cj(record, "date")),
        "hazardNo": hazard_no,
        "hazardType": _hazard_type(record.get("hazard_type") or record.get("risk_category")),
        "hazardLevel": _hazard_level(record.get("hazard_level")),
        "hazardDesc": _opt_str(
            _cj(record, "hazard_description") or _cj(record, "problems")
            or record.get("hazard_desc") or record.get("risk") or record.get("top1_risk")
        ),
        "hazardLocation": _opt_str(
            record.get("location") or record.get("section") or _cj(record, "part")
        ),
        "problemClause": _problem_clauses(record),
        "photoUrls": _csv_urls(photo_urls, public_file_url),
        "rectifyRequirements": _opt_str(
            _cj(record, "requirement") or _cj(record, "rectify_requirements")
            or "请立即组织整改，并在完成后提交整改回复申请复查"
        ),
        "rectifyDeadline": _fmt_date(_cj(record, "deadline") or record.get("deadline"))
        or None,
        "rectifyStatus": status if status in _RECTIFY_STATUSES else None,
        "createdTime": _fmt_datetime(created_time or record.get("created_at")) or None,
        "updatedTime": _fmt_datetime(updated_time or record.get("updated_at")) or None,
    }
    payload = _emit(payload)
    _check_required(
        payload,
        ("id", "projectCode", "enterpriseCode", "officerUserCode", "officerUserName"),
        "013",
    )
    return payload


def map_sup014(
    record: dict[str, Any],
    *,
    project_code: str,
    sender_user_code: str,
    sender_enterprise_code: str,
    reciver_enterprise_code: str,
    notice_no: str,
    recipient_unit: str,
    content: str,
    project_name: str | None = None,
    sender_user_name: str | None = None,
    reciver_user_code: str | None = None,
    reciver_user_name: str | None = None,
    notice_type: str = "安全",
    status: str = "已发送",
    related_hazards: list[str] | None = None,
    update_code: str | None = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
    issue_date: Any = None,
    issue_time: Any = None,
    created_time: Any = None,
    updated_time: Any = None,
) -> dict[str, Any]:
    """安全隐患整改通知（RECTIFY_NOTICE），GDAQ30308 / Document(RECTIFICATION)。

    平台必填（且为业务主键，缺一个即 MISSING_BIZKEY）：
    `projectCode` / `senderEnterpriseCode` / `noticeNo` / `issueDate` /
    `reciverEnterpriseCode` / `recipientUnit` / `noticeType` / `issueTime` /
    `content` / `status` / `senderUserCode`。
    - 发送方 = 本监理单位（enterprise.py 取参建树 SUPERVISION 节点用户编码）；
    - 接收方 = 施工总承包企业编码（同一处取 GENERAL_CONTRACTOR 节点）；
      缺任一企业编码直接拒推，后退到空值会被平台整条拒收。
    - 如文档明确：不允许推 `hazardCode`，关联隐患只能走 `relatedHazards`。
    """
    rid = record.get("id")
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "noticeCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "senderUserCode": _opt_str(sender_user_code),
        "senderUserName": _opt_str(sender_user_name),
        "senderEnterpriseCode": _clean_str(sender_enterprise_code),
        "relatedHazards": ",".join(
            [h for h in (related_hazards or []) if _clean_str(h)]
        ) or None,
        "attachmentUrls": _csv_urls(photo_urls, public_file_url),
        "noticeNo": _clean_str(notice_no),
        "noticeType": _clean_str(notice_type),
        "issueDate": _fmt_date(issue_date or record.get("record_date") or _cj(record, "date")),
        "issueTime": _fmt_datetime(issue_time or created_time or record.get("created_at")),
        "recipientUnit": _clean_str(recipient_unit),
        "reciverEnterpriseCode": _clean_str(reciver_enterprise_code),
        "reciverUserCode": _opt_str(reciver_user_code),
        "reciverUserName": _opt_str(reciver_user_name),
        "content": _clean_str(content),
        "status": _clean_str(status),
        "createdTime": _fmt_datetime(created_time or record.get("created_at")) or None,
        "updatedTime": _fmt_datetime(updated_time or record.get("updated_at")) or None,
    }
    payload = _emit(payload)
    _check_required(
        payload,
        ("id", "projectCode", "senderUserCode", "senderEnterpriseCode",
         "noticeNo", "noticeType", "issueDate", "issueTime", "recipientUnit",
         "reciverEnterpriseCode", "content", "status"),
        "014",
    )
    return payload


def map_sup026_rectify_notice(
    record: dict[str, Any],
    *,
    project_code: str,
    sign_user_code: str,
    sign_user_name: str,
    project_name: str | None = None,
    supervision_org_name: str | None = None,
    recipient: str | None = None,
    notice_reason: str | None = None,
    notice_content: str | None = None,
    related_hazards: list[str] | None = None,
    update_code: str | None = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
    issue_date: Any = None,
) -> dict[str, Any]:
    """监理通知单（ZL_RECTIFY_NOTICE），本地 Document(NOTICE_QUALITY)/GD-B-215。

    平台必填只有 4 项：`id` / `projectCode` / `signUserCode` / `signUserName`
    （签发人 = 总监/总监代表/专业监理工程师，取文书创建人的穗建通 userCode）。
    - 其余字段全部可选，本地没有对应内容就不带，不拿空串冒充。
    - 文档无 `status` / 企业编码 / `issueTime`：与 SUP-014 整改通知不是同一实体，
      不要把 014 的必填清单套过来，否则平台会因未知字段或缺失校验拒收。
    - `noticeContent` 由调用方把「问题 + 要求（+ 时限）」合并成一段正文。
    - `relatedHazards` 为逗号拼接字符串（文档口径），不是数组。
    """
    rid = record.get("id")
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "noticeCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "recipient": _opt_str(recipient),
        "noticeReason": _opt_str(notice_reason),
        "noticeContent": _opt_str(notice_content),
        "supervisionOrgName": _opt_str(supervision_org_name),
        "issueDate": _fmt_date(
            issue_date or record.get("record_date") or _cj(record, "date")
            or record.get("created_at")
        ),
        "relatedHazards": ",".join(
            [h for h in (related_hazards or []) if _clean_str(h)]
        ) or None,
        "attachmentUrls": _csv_urls(photo_urls, public_file_url),
        "signUserCode": _opt_str(sign_user_code or record.get("sign_user_code")),
        "signUserName": _opt_str(sign_user_name or record.get("sign_user_name")),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "signUserCode", "signUserName"), "026",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-027 危大工程监理巡视检查记录（PATROL_INSPECTION_RECORD，GDAQ30306）
# ---------------------------------------------------------------------------

def _yes_no_int(value: Any) -> int | None:
    """平台 0/1 布尔：认「有/符合/是」→1，「没有/不符合/否」→0，其余不带。"""
    text = _clean_str(value).lower()
    if text in {"1", "true", "yes", "有", "是", "符合", "符合要求", "合格", "已履行", "到位"}:
        return 1
    if text in {"0", "false", "no", "没有", "无", "否", "不符合", "不合格", "未履行", "缺失"}:
        return 0
    return None


def _time_range(start: Any, end: Any) -> str | None:
    """旁站/检查时间：平台要 `08:00-12:00` 这种区间，只给一端也要能读出。"""
    def hhmm(value: Any) -> str:
        if value is None:
            return ""
        text = _fmt_time(value) if not isinstance(value, str) else value.strip()
        for sep in ("T", " "):
            if sep in text and ":" in text:
                return text.split(sep)[-1][:5]
        return text[:5] if ":" in text else ""
    a, b = hhmm(start), hhmm(end)
    if not a and not b:
        return None
    return f"{a}-{b}" if a and b else (a or b)


def _checklist_summary(record: dict[str, Any]) -> str | None:
    """巡视内容 → 平台 `planExecute` 之外的可读摘要（非合规项优先，其次全量）。"""
    rows = _cj(record, "checklist")
    if not isinstance(rows, list):
        results = _cj(record, "checklist_results")
        if isinstance(results, dict) and results:
            try:
                from app.services.hazard_checklists import checklist_payload
                rows = checklist_payload(
                    record.get("hazard_type") or _cj(record, "hazard_type"), results,
                )
            except Exception:  # noqa: BLE001
                rows = None
    if not isinstance(rows, list) or not rows:
        return None
    lines: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = _clean_str(row.get("item"))
        result = _clean_str(row.get("result"))
        detail = _clean_str(row.get("record"))
        if not item:
            continue
        text = f"{item}：{result or detail}"
        if detail and detail != result:
            text = f"{item}：{result}（{detail}）" if result else f"{item}：{detail}"
        lines.append(text)
    return "；".join(lines) or None


def map_sup027_patrol_inspection(
    record: dict[str, Any],
    *,
    project_code: str,
    enterprise_code: str,
    check_user_code: str,
    check_user_name: str,
    update_code: str | None = None,
    project_name: str | None = None,
    construction_unit: str | None = None,
    supervisor_signer: str | None = None,
    chief_supervisor: str | None = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
    created_time: Any = None,
) -> dict[str, Any]:
    """危大工程监理巡视检查记录（PATROL_INSPECTION_RECORD），WorkRecord(危大工程巡视)。

    平台必填：`id` / `projectCode` / `enterpriseCode` / `checkUserCode` /
    `checkUserName`（检查人 = 记录创建人，企业取参建树监理节点）。
    其余按本地 content_json/扩展列有则带：
    - `workDate` ← record_date，`subProjectName` ← hazard_type/hazard_name，
      `alongsideTime` ← 起止时间 `HH:mm-HH:mm`；
    - `preReportDone` / `specialWorkerMatch` / `certPersonMatch` 为 0/1，
      本地没写清楚就不带（不拿「符合要求」冒充 1）；
    - `planExecute` 取巡视检查项摘要，`otherInfo` 取问题及处理情况；
    - 签名类字段取内容里登记的名字，或由 router 传入的项目岗位人员姓名。
    """
    rid = record.get("id")
    c = record.get("content_json") or {}
    hazard_name = _opt_str(record.get("hazard_type") or c.get("hazard_name")
                           or _cj(record, "hazard_type"))
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "inspectionCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "enterpriseCode": _clean_str(enterprise_code),
        "workDate": _fmt_date(record.get("record_date") or _cj(record, "date")),
        "weather": _opt_str(record.get("weather")),
        "windPower": _opt_str(c.get("wind") or c.get("wind_force") or record.get("wind")),
        "subProjectName": hazard_name,
        "constructionUnit": _opt_str(construction_unit),
        "subcontractUnit": _opt_str(c.get("subcontract_unit")),
        "alongsideTime": _time_range(
            record.get("inspection_start_time") or c.get("start_time"),
            record.get("inspection_end_time") or c.get("end_time"),
        ),
        "preReportDone": _yes_no_int(c.get("pre_report_done")),
        "builderSafetyStaff": _opt_str(c.get("builder_safety_staff")),
        "subSafetyStaff": _opt_str(c.get("sub_safety_staff")),
        "techDisclosureInfo": _opt_str(c.get("tech_disclosure_info")),
        "specialWorkerMatch": _yes_no_int(c.get("special_worker_match")),
        "certPersonMatch": _yes_no_int(c.get("cert_person_match")),
        "emergencyPrepare": _opt_str(c.get("emergency_prepare")),
        "alertZone": _opt_str(c.get("alert_zone")),
        "planExecute": _checklist_summary(record) or _opt_str(c.get("plan_execute")),
        "otherInfo": _opt_str(record.get("problems") or record.get("inspection_remark")
                              or c.get("other_info")),
        "builderSafetyOfficer": _opt_str(c.get("builder_safety_officer")),
        "subSafetyOfficer": _opt_str(c.get("sub_safety_officer")),
        "supervisorChecker": _opt_str(c.get("supervisor_checker") or supervisor_signer
                                      or record.get("supervisor")),
        "checkDate": _fmt_date(
            c.get("check_date") or record.get("record_date") or _cj(record, "date")
        ),
        "chiefSupervisor": _opt_str(c.get("chief_supervisor") or chief_supervisor),
        "reviewDate": _fmt_date(c.get("review_date") or record.get("review_date")),
        "checkUserCode": _opt_str(check_user_code),
        "checkUserName": _opt_str(check_user_name),
        "attachmentUrls": _csv_urls(photo_urls, public_file_url),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "enterpriseCode",
                  "checkUserCode", "checkUserName"), "027",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-028 安全监理日志（SUPERVISOR_SAFETY_LOG，GDAQ30303）
# ---------------------------------------------------------------------------

def map_sup028_safety_log(
    record: dict[str, Any],
    *,
    project_code: str,
    log_user_code: str,
    log_user_name: str,
    chief_review_user_code: str,
    chief_review_user_name: str,
    update_code: str | None = None,
    project_name: str | None = None,
    review_time: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
    created_time: Any = None,
) -> dict[str, Any]:
    """安全监理日志（SUPERVISOR_SAFETY_LOG），Document(anquan_jianli_rizhi)。

    平台必填：`id` / `projectCode` / `logDate` / `logUserCode` / `logUserName` /
    `chiefReviewUserCode` / `chiefReviewUserName` / `reviewTime`。
    - 记录人取文书创建人；总监审签人取项目主岗「总监理工程师/总监代表」，
      未登记或未绑定穗建通直接拒推（不拿其他人顶替）；
    - `reviewTime` 平台口径 `yyyy-MM-dd HH:mm:ss.SSS`；
    - `logImages` 文档允许 JSON 数组，这里按数组传（与照片其他接口的逗号口径不同）。
    """
    rid = record.get("id")
    c = record.get("content_json") or {}
    log_date = _fmt_date(record.get("record_date") or c.get("date"))
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "safetyLogCode": _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "logDate": log_date,
        "weather": _opt_str(c.get("weather_am") or c.get("weather") or record.get("weather")),
        "safetyPatrolDesc": _opt_str(
            c.get("safety_check") or c.get("inspection_note"),
        ),
        "hazardFoundCount": _opt_num(c.get("hazard_found_count")),
        "hazardHandlingDesc": _opt_str(c.get("hazard_handling_desc")),
        "safetyEducationDesc": _opt_str(c.get("safety_education_desc")),
        "specialWorkCheckDesc": _opt_str(c.get("special_work_check_desc")),
        "dangerousProjectDesc": _opt_str(
            c.get("hazard_status") or c.get("weida_status"),
        ),
        "otherSafetyDesc": _opt_str(c.get("other") or record.get("remark")),
        "logImages": _photos(photo_urls, public_file_url),
        "logUserCode": _opt_str(log_user_code),
        "logUserName": _opt_str(log_user_name),
        "chiefReviewUserCode": _opt_str(chief_review_user_code),
        "chiefReviewUserName": _opt_str(chief_review_user_name),
        "reviewTime": _fmt_datetime_ms(
            review_time or c.get("review_date") or record.get("created_at")
        ),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "logDate", "logUserCode", "logUserName",
                  "chiefReviewUserCode", "chiefReviewUserName", "reviewTime"),
        "028",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-029 会议纪要（SUPERVISOR_MEETING_MINUTES，GD-B-217）
# ---------------------------------------------------------------------------

def _meeting_participants(attendees: Any) -> list[dict[str, str]] | None:
    """参会单位及人员 → 平台 `participants` [{unit, personnel}]。

    本地 `attendees` 是整段文本（可换行/逗号分隔），拆不出可靠的「单位 + 人名」，
    所以不编造拆分，整段放进 `personnel`；文本为空则不带该字段。
    """
    text = _clean_str(attendees)
    if not text:
        return None
    return [{"unit": "", "personnel": text}]


def map_sup029_meeting_minutes(
    record: dict[str, Any],
    *,
    project_code: str,
    update_code: str | None = None,
    project_name: str | None = None,
    issue_org_name: str | None = None,
    host_user_code: str | None = None,
    host_user_name: str | None = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """会议纪要（SUPERVISOR_MEETING_MINUTES），本地 MeetingMinute / GD-B-217。

    平台必填只有 `id` / `projectCode`，其余可选：
    - `meetingName` ← title，`meetingDate` ← meeting_date（yyyy-MM-dd），
      `meetingPlace` ← location，`host`/`hostUserName` ← host；
    - `meetingTopics` 取 topics 的题目拼接 + content 摘要（平台是纯文本字段）；
    - `participatingUnits` 取 attendees 原文，不拆单位/人名；
    - 页数（attachmentTotalPages/textPages/signInPages）本地没有登记，不带。
    """
    rid = record.get("id")
    topics_raw = record.get("topics")
    topics: list[str] = []
    if isinstance(topics_raw, str):
        try:
            loaded = json.loads(topics_raw or "[]")
        except ValueError:
            loaded = None
        topics_raw = loaded if isinstance(loaded, list) else []
    if isinstance(topics_raw, (list, tuple)):
        for item in topics_raw:
            if isinstance(item, dict):
                text = _clean_str(item.get("topic"))
                conclusion = _clean_str(item.get("conclusion"))
                if text:
                    topics.append(f"{text}：{conclusion}" if conclusion else text)
            else:
                text = _clean_str(item)
                if text:
                    topics.append(text)
    meeting_topics = "；".join(topics) or _opt_str(record.get("content"))
    attendees = _clean_str(record.get("attendees"))
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "meetingCode": _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "meetingName": _opt_str(record.get("title")),
        "meetingDate": _fmt_date(record.get("meeting_date")),
        "meetingPlace": _opt_str(record.get("location")),
        "organizerUnit": _opt_str(issue_org_name),
        "host": _opt_str(record.get("host")),
        "hostUserCode": _opt_str(host_user_code),
        "hostUserName": _opt_str(host_user_name or record.get("host")),
        "meetingTopics": meeting_topics or None,
        "participatingUnits": attendees or None,
        "issueOrgName": _opt_str(issue_org_name),
        "issueDate": _fmt_date(record.get("meeting_date")),
        "participants": _meeting_participants(attendees),
        "attachmentUrls": _csv_urls(photo_urls, public_file_url),
    }
    payload = _emit(payload)
    _check_required(payload, ("id", "projectCode"), "029")
    return payload


# ---------------------------------------------------------------------------
# SUP-030 安全隐患整改通知回复（HAZARD_RECTIFY_REPLY_FORM，GDAQ30309）
# ---------------------------------------------------------------------------

def map_sup030_rectify_reply_form(
    record: dict[str, Any],
    *,
    project_code: str,
    notice_code: str,
    project_name: str | None = None,
    update_code: str | None = None,
    review_result: str | None = None,
    review_user: tuple[str, str] | None = None,
    review_time: Any = None,
    chief_review: str | None = None,
    chief_user: tuple[str, str] | None = None,
    chief_time: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """安全隐患整改通知回复（HAZARD_RECTIFY_REPLY_FORM），Document(RECTIFY_REPLY)。

    平台必填：`id` / `projectCode` / `noticeCode`（通知单的平台编码）。

    协同口径（文档「协同填报说明」）：本应用只推本方复查字段，施工方负责的
    整改内容不重推。两级复查：
    - 第一级专监 `reviewResult/reviewUserName/reviewUserCode/reviewTime`，
      不通过则退回再整改；
    - 第二级总监 `chiefReview/chiefUserName/chiefUserCode/chiefTime`，通过即闭环。
    `review_user` / `chief_user` 为 (姓名, userCode) 二元组，缺任一项整组不带。
    """
    rid = record.get("id")
    rv_name, rv_code = (review_user or ("", ""))
    cr_name, cr_code = (chief_user or ("", ""))
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "replyCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "noticeCode": _clean_str(notice_code),
        "reviewResult": _opt_str(review_result),
        "reviewPhotos": _csv_urls(photo_urls, public_file_url),
        "reviewTime": _fmt_datetime(review_time),
        "reviewUserName": _opt_str(rv_name),
        "reviewUserCode": _opt_str(rv_code),
        "chiefReview": _opt_str(chief_review),
        "chiefUserName": _opt_str(cr_name),
        "chiefUserCode": _opt_str(cr_code),
        "chiefTime": _fmt_datetime(chief_time),
    }
    payload = _emit(payload)
    _check_required(payload, ("id", "projectCode", "noticeCode"), "030")
    return payload


# ---------------------------------------------------------------------------
# SUP-031/032 隐患 / 质量 整改回复（HAZARD_RECTIFY_REPLY / ZL_HAZARD_RECTIFY_REPLY）
# ---------------------------------------------------------------------------

def _review_status(value: Any) -> bool | None:
    """复查是否合格：只认明确的是/否，说不清就不带（不猜）。"""
    if isinstance(value, bool):
        return value
    text = _clean_str(value).lower()
    if text in {"1", "true", "yes", "合格", "通过", "已整改", "是"}:
        return True
    if text in {"0", "false", "no", "不合格", "不通过", "驳回", "否"}:
        return False
    return None


def _map_rectify_reply(
    record: dict[str, Any],
    *,
    project_code: str,
    hazard_code: str,
    sup_code: str,
    project_name: str | None = None,
    update_code: str | None = None,
    review_status: Any = None,
    review_result: str | None = None,
    review_user: tuple[str, str] | None = None,
    review_time: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """隐患/质量整改回复共用的字段模型（两个接口字段完全一致，仅编码前缀不同）。

    平台必填：`id` / `projectCode` / `hazardCode`（上游记录的平台编码）/
    `reviewStatus`（boolean，复查是否合格，必填）。
    `reviewResult` 文档定义为「复查不合格原因」，合格时不应该塞合格结论。
    """
    rid = record.get("id")
    name, code = (review_user or ("", ""))
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "replyCode": _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "hazardCode": _clean_str(hazard_code),
        "reviewStatus": _review_status(review_status),
        "reviewResult": _opt_str(review_result),
        "reviewPhotos": _csv_urls(photo_urls, public_file_url),
        "reviewTime": _fmt_datetime(review_time),
        "reviewUserName": _opt_str(name),
        "reviewUserCode": _opt_str(code),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "hazardCode", "reviewStatus"), sup_code)
    return payload


def map_sup031_hazard_reply(
    record: dict[str, Any],
    *,
    project_code: str,
    hazard_code: str,
    project_name: str | None = None,
    update_code: str | None = None,
    review_status: Any = None,
    review_result: str | None = None,
    review_user: tuple[str, str] | None = None,
    review_time: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """安全隐患记录整改回复（HAZARD_RECTIFY_REPLY，GDAQ2030204-1）。"""
    return _map_rectify_reply(
        record, project_code=project_code, hazard_code=hazard_code, sup_code="031",
        project_name=project_name, update_code=update_code,
        review_status=review_status, review_result=review_result,
        review_user=review_user, review_time=review_time,
        photo_urls=photo_urls, public_file_url=public_file_url,
    )


def map_sup032_quality_reply(
    record: dict[str, Any],
    *,
    project_code: str,
    hazard_code: str,
    project_name: str | None = None,
    update_code: str | None = None,
    review_status: Any = None,
    review_result: str | None = None,
    review_user: tuple[str, str] | None = None,
    review_time: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """质量问题记录整改回复（ZL_HAZARD_RECTIFY_REPLY）。"""
    return _map_rectify_reply(
        record, project_code=project_code, hazard_code=hazard_code, sup_code="032",
        project_name=project_name, update_code=update_code,
        review_status=review_status, review_result=review_result,
        review_user=review_user, review_time=review_time,
        photo_urls=photo_urls, public_file_url=public_file_url,
    )


# ---------------------------------------------------------------------------
# SUP-033 监理通知回复单（ZL_RECTIFY_NOTICE_REPLY，GD-B-216）
# ---------------------------------------------------------------------------

def map_sup033_notice_reply(
    record: dict[str, Any],
    *,
    project_code: str,
    update_code: str | None = None,
    project_name: str | None = None,
    review_org_name: str | None = None,
    review_user: tuple[str, str] | None = None,
    review_opinion: str | None = None,
    review_date: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """监理通知回复单（ZL_RECTIFY_NOTICE_REPLY），本地 Document(NOTICE_QUALITY) 的复查栏。

    平台必填只有 `id` / `projectCode`：文档给的是施工方填的回复单（回复正文由
    施工方负责），本方只补「监理复查」四个字段，其余不推。
    注意路径在 `/e-api/ods/push/zl_rectify_notice_reply`（**没有** supervision/ 前缀）。
    """
    rid = record.get("id")
    name, code = (review_user or ("", ""))
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "replyCode": _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "reviewOpinion": _opt_str(review_opinion),
        "reviewDate": _fmt_date(review_date),
        "reviewOrgName": _opt_str(review_org_name),
        "reviewUserCode": _opt_str(code),
        "reviewUserName": _opt_str(name),
        "reviewPhotos": _csv_urls(photo_urls, public_file_url),
    }
    payload = _emit(payload)
    _check_required(payload, ("id", "projectCode"), "033")
    return payload


# ---------------------------------------------------------------------------
# SUP-034 工程开工令（SUPERVISOR_ENGINEERING_ORDER，GD-B-210）
# ---------------------------------------------------------------------------

def _issue_org(project_name: str | None, org: str | None) -> str | None:
    return _opt_str(org or project_name)


def map_sup034_engineering_order_start(
    record: dict[str, Any],
    *,
    project_code: str,
    sign_user_code: str,
    sign_user_name: str,
    project_name: str | None = None,
    update_code: str | None = None,
    issue_org_name: str | None = None,
    recipient: str | None = None,
    start_date: Any = None,
    issue_date: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """工程开工令（SUPERVISOR_ENGINEERING_ORDER），Document(gd_b_210_kaigong)。

    平台必填：`id` / `projectCode` / `instructionType`（固定 START）/
    `signUserCode` / `signUserName`（签发人 = 总监）。文档无 `enterpriseCode`。
    `startDate` 为 START 类型专用字段，来自表单「开工日期」。
    """
    rid = record.get("id")
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "orderCode": _opt_str(update_code),
        "instructionType": "START",
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "recipient": _opt_str(recipient),
        "startDate": _fmt_date(start_date),
        "issueOrgName": _issue_org(project_name, issue_org_name),
        "issueDate": _fmt_date(issue_date),
        "attachmentUrls": _csv_urls(photo_urls, public_file_url),
        "signUserCode": _opt_str(sign_user_code),
        "signUserName": _opt_str(sign_user_name),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "instructionType", "signUserCode", "signUserName"),
        "034",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-035 暂时停止施工通知（ENGINEERING_ORDER，GDAQ30310）
# ---------------------------------------------------------------------------

def map_sup035_engineering_order_stop(
    record: dict[str, Any],
    *,
    project_code: str,
    enterprise_code: str,
    sign_user_code: str,
    sign_user_name: str,
    project_name: str | None = None,
    update_code: str | None = None,
    issue_org_name: str | None = None,
    recipient: str | None = None,
    notice_no: str | None = None,
    hazard_content: str | None = None,
    stop_time: Any = None,
    stop_part: str | None = None,
    rectify_requirements: str | None = None,
    notice_date: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """暂时停止施工通知（ENGINEERING_ORDER），Document(gd_b_211_zanting)。

    平台必填：`id` / `projectCode` / `enterpriseCode` / `signUserCode` / `signUserName`。
    `stopTime` 格式 `yyyy-MM-dd HH:mm:ss`（表单「暂停开始时间」）。
    """
    rid = record.get("id")
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "orderCode": _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "enterpriseCode": _clean_str(enterprise_code),
        "noticeNo": _opt_str(notice_no),
        "toUnit": _opt_str(recipient),
        "hazardContent": _opt_str(hazard_content),
        "stopTime": _fmt_datetime(stop_time),
        "stopPart": _opt_str(stop_part),
        "rectifyRequirements": _opt_str(rectify_requirements),
        "supervisorOrg": _issue_org(project_name, issue_org_name),
        "chiefSupervisor": _opt_str(sign_user_name),
        "noticeDate": _fmt_date(notice_date),
        "attachmentUrls": _csv_urls(photo_urls, public_file_url),
        "signUserCode": _opt_str(sign_user_code),
        "signUserName": _opt_str(sign_user_name),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "enterpriseCode", "signUserCode", "signUserName"),
        "035",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-036 安全监理工作联系单（CONTACT_SHEET，GDAQ30307）
# ---------------------------------------------------------------------------

def map_sup036_contact_sheet(
    record: dict[str, Any],
    *,
    project_code: str,
    enterprise_code: str,
    sign_user_code: str,
    sign_user_name: str,
    subject: str,
    content: str,
    project_name: str | None = None,
    update_code: str | None = None,
    issue_org_name: str | None = None,
    recipient: str | None = None,
    receiver_enterprise_code: str | None = None,
    contact_date: Any = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """安全监理工作联系单（CONTACT_SHEET），Document(gdaq_30307_lianxi)。

    平台必填：`id` / `projectCode` / `enterpriseCode` / `subject` / `content` /
    `signUserCode` / `signUserName`（签发人 = 总监）。
    `receiverEnterpriseCode` 平台要求「须在平台已存在」，本地未登记就不带，
    由平台按 `toUnit` 合并；`subject`/`content` 来自表单「事由」「安全问题描述+要求」。
    """
    rid = record.get("id")
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "contactCode": _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "enterpriseCode": _clean_str(enterprise_code),
        "toUnit": _opt_str(recipient),
        "receiverEnterpriseCode": _opt_str(receiver_enterprise_code),
        "subject": _clean_str(subject),
        "content": _clean_str(content),
        "supervisorOrg": _issue_org(project_name, issue_org_name),
        "chiefSupervisor": _opt_str(sign_user_name),
        "contactDate": _fmt_date(contact_date),
        "attachmentUrls": _csv_urls(photo_urls, public_file_url),
        "signUserCode": _opt_str(sign_user_code),
        "signUserName": _opt_str(sign_user_name),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "enterpriseCode", "subject", "content",
                  "signUserCode", "signUserName"),
        "036",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-037 工程变更管理台账（SUPERVISOR_CHANGE_LEDGER，GD-B-218）
# ---------------------------------------------------------------------------

def _change_seq_no(value: Any, fallback: Any) -> int | None:
    """判重序号：从变更编号末尾数字提取，提取不到用本地记录 id（项目内唯一）。"""
    text = _clean_str(value)
    nums = re.findall(r"\d+", text)
    if nums:
        try:
            return int(nums[-1])
        except ValueError:
            pass
    try:
        return int(fallback)
    except (TypeError, ValueError):
        return None


def map_sup037_change_ledger(
    record: dict[str, Any],
    *,
    project_code: str,
    seq_no: Any,
    register_user_code: str,
    register_user_name: str,
    project_name: str | None = None,
    update_code: str | None = None,
    received_date: Any = None,
    change_content: str | None = None,
    change_order_no: str | None = None,
    change_professional: str | None = None,
    implementation_date: Any = None,
) -> dict[str, Any]:
    """工程变更管理台账（SUPERVISOR_CHANGE_LEDGER），Document(gd_b_218_biangeng)。

    平台必填：`id` / `projectCode` / `seqNo`（Integer，项目内唯一判重）/
    `registerUserCode` / `registerUserName`（登记人 = 文书创建人）。
    `seqNo` 本地无独立整数列，取变更编号末尾数字或本地 id，保证稳定唯一。
    """
    rid = record.get("id")
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "changeCode": _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "seqNo": _change_seq_no(seq_no, rid),
        "receivedDate": _fmt_date(received_date),
        "changeContent": _opt_str(change_content),
        "changeOrderNo": _opt_str(change_order_no),
        "changeProfessional": _opt_str(change_professional),
        "implementationDate": _fmt_date(implementation_date),
        "registerUserCode": _opt_str(register_user_code),
        "registerUserName": _opt_str(register_user_name),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "seqNo", "registerUserCode", "registerUserName"),
        "037",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-038 施工安全监理周报（SUPERVISOR_WEEKLY_REPORT，GDAQ30304）
# ---------------------------------------------------------------------------

def _iso_week(value: Any) -> str | None:
    """报告周：平台口径 yyyy-Www（如 2026-W42），从周期起始日期推算。"""
    from datetime import date as _date
    if isinstance(value, _date):
        iso = value.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    text = str(value or "").strip()[:10]
    try:
        d = _date.fromisoformat(text)
    except ValueError:
        return None
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def map_sup038_weekly_report(
    record: dict[str, Any],
    *,
    project_code: str,
    week_start: Any,
    week_end: Any,
    compile_user_code: str,
    compile_user_name: str,
    chief_review_user_code: str,
    chief_review_user_name: str,
    project_name: str | None = None,
    update_code: str | None = None,
    report_week: str | None = None,
    safety_situation: str | None = None,
    problems_and_handling: str | None = None,
    hazard_open_count: Any = None,
    hazard_closed_count: Any = None,
    next_week_focus: str | None = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """施工安全监理周报（SUPERVISOR_WEEKLY_REPORT），Document(gd_b_223_zhoubao)。

    平台必填：`id` / `projectCode` / `reportWeek`（yyyy-Www）/ `weekStart` /
    `weekEnd` / `compileUserCode` / `compileUserName` / `chiefReviewUserCode` /
    `chiefReviewUserName`。`reportWeek` 未显式给出时从 `weekStart` 推算。
    """
    rid = record.get("id")
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "weeklyReportCode": _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "reportWeek": _opt_str(report_week) or _iso_week(week_start),
        "weekStart": _fmt_date(week_start),
        "weekEnd": _fmt_date(week_end),
        "safetySituation": _opt_str(safety_situation),
        "problemsAndHandling": _opt_str(problems_and_handling),
        "hazardOpenCount": _opt_num(hazard_open_count),
        "hazardClosedCount": _opt_num(hazard_closed_count),
        "nextWeekFocus": _opt_str(next_week_focus),
        "attachmentUrls": _photos(photo_urls, public_file_url),
        "compileUserCode": _opt_str(compile_user_code),
        "compileUserName": _opt_str(compile_user_name),
        "chiefReviewUserCode": _opt_str(chief_review_user_code),
        "chiefReviewUserName": _opt_str(chief_review_user_name),
    }
    payload = _emit(payload)
    _check_required(
        payload, ("id", "projectCode", "reportWeek", "weekStart", "weekEnd",
                  "compileUserCode", "compileUserName",
                  "chiefReviewUserCode", "chiefReviewUserName"),
        "038",
    )
    return payload


# ---------------------------------------------------------------------------
# SUP-039~044 文档型接口通用引擎（字段模式一致：id/projectCode 必填 + 文本 + 岗位人员）
# ---------------------------------------------------------------------------

# 平台字段 → (content 键, 取值类型)；只列语义明确对应的字段，勉强对应的不映射，
# 宁可少带也不要把本地字段硬塞进平台字段污染数据中台。
_DOC_INTERFACE_CONFIG: dict[str, dict] = {
    "039": {  # 工程质量事故监理报告 GD-B-222
        "code_key": "accidentReportCode",
        "map": {
            "accidentTime": ("occur_time", "datetime"),
            "accidentPart": ("part", "str"),
            "accidentNature": ("level", "str"),
            "processCauseAnalysis": ("cause_analysis", "str"),
            "directEconomicLoss": ("loss_estimate", "num"),
        },
        "org_key": "supervisorOrg",
        "user_keys": ("reportUserCode", "reportUserName"),
    },
    "040": {  # 工程监理档案移交目录 GD-B-224
        "code_key": "handoverCode",
        "map": {
            "archiveTitle": ("archive_name", "str"),
            "textVolumes": ("volume_count", "num"),
            "remark": ("remark", "str"),
            "transferDate": ("date", "date"),
        },
        "org_key": "supervisorOrg",
        "user_keys": ("transferUserCode", "transferUserName"),
        "seq": ("archive_name", "seqNo"),
    },
    "042": {  # 项目监理机构印章使用授权书 GD-B-24
        "code_key": "sealAuthCode",
        "map": {
            "sealName": ("seal_name", "str"),
            "authDate": ("date", "date"),
        },
        "org_key": "supervisorUnit",
        "user_keys": ("handleUserCode", "handleUserName"),
    },
    "043": {  # 工程项目监理规划 GD-B-27
        "code_key": "planCode",
        "map": {
            "projectOverview": ("supervision_scope", "str"),
            "workScopeContentTarget": ("work_goal", "str"),
            "organizationCoordination": ("organization", "str"),
            "workFacilities": ("work_method", "str"),
            "planDate": ("date", "date"),
        },
        "org_key": "supervisorUnit",
        "user_keys": ("compileUserCode", "compileUserName"),
    },
    "044": {  # 监理实施细则 GD-B-28
        "code_key": "rulesCode",
        "map": {
            "specialtyName": ("specialty", "str"),
            "specialtyFeatures": ("specialty_feature", "str"),
            "workFlow": ("work_flow", "str"),
            "workKeyPoints": ("control_points", "str"),
            "workMethodsMeasures": ("work_method", "str"),
            "rulesDate": ("date", "date"),
        },
        "org_key": "supervisorOrg",
        "user_keys": ("compileUserCode", "compileUserName"),
    },
    "045": {  # 项目监理机构审查表 GD-B-29
        "code_key": "reviewCode",
        "map": {
            "reviewedDocument": ("review_item", "str"),
            "reviewOpinion": ("review_opinion", "str"),
            "reviewDate": ("date", "date"),
        },
        "org_key": "supervisorOrg",
        "user_keys": ("reviewUserCode", "reviewUserName"),
    },
}


def map_document_interface(
    sup_code: str,
    record: dict[str, Any],
    *,
    project_code: str,
    project_name: str | None = None,
    update_code: str | None = None,
    org_name: str | None = None,
    person: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """文档型接口通用 mapper：按 _DOC_INTERFACE_CONFIG 的字段映射拼装报文。

    必填骨架 `id`/`projectCode`，其余字段本地 content 有且语义明确才带；
    `xxxCode` 更新回传、首推不带。人员字段（报告人/移交人/经办人/编制人/审查人）
    统一为 (姓名, userCode) 二元组，任一缺失整组不带。
    """
    cfg = _DOC_INTERFACE_CONFIG.get(sup_code)
    if cfg is None:
        raise ValueError(f"未知文档型接口：{sup_code}")
    rid = record.get("id")
    c = record.get("content_json") or {}
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        cfg["code_key"]: _opt_str(update_code),
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        cfg["org_key"]: _opt_str(org_name),
    }
    for platform_key, (content_key, kind) in cfg["map"].items():
        raw = c.get(content_key)
        if kind == "date":
            value = _fmt_date(raw)
        elif kind == "datetime":
            value = _fmt_datetime(raw)
        elif kind == "num":
            value = _opt_num(raw)
        else:
            value = _opt_str(raw)
        if value not in (None, ""):
            payload[platform_key] = value
    # 判重序号（档案移交目录）：从档案名称末尾数字提取，取不到用本地 id
    if "seq" in cfg:
        seq = _change_seq_no(c.get(cfg["seq"][0]), rid)
        if seq is not None:
            payload[cfg["seq"][1]] = seq
    name, code = (person or ("", ""))
    if code:
        payload[cfg["user_keys"][0]] = code
    if name:
        payload[cfg["user_keys"][1]] = name
    payload = _emit(payload)
    _check_required(payload, ("id", "projectCode"), sup_code)
    return payload


# ---------------------------------------------------------------------------
# SUP-021 见证取样（已下线：平台新目录无此接口，保留映射仅作历史参考）
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# SUP-021 见证取样（已下线：平台新目录无此接口，保留映射仅作历史参考）
# ---------------------------------------------------------------------------
def map_sup021(
    record: dict[str, Any],
    *,
    project_code: str,
    witness_person: str,
    user_code: str | None = None,
    photo_urls: list[str] | None = None,
    created_time: Any,
    updated_time: Any,
    witness_person_id: str | None = None,
    public_file_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """见证取样（SUPERVISOR_WITNESS_SAMPLING）。JL-JZ 表 / witness_* 列。

    sampleNo 必填：台账序号/编号没有就拒收（不编造假编号污染对端）。
    """
    rid = record.get("id")
    sample_no = _opt_str(
        record.get("doc_number") or _cj(record, "batch_no") or _cj(record, "serial_no")
    )
    payload: dict[str, Any] = {
        "id": int(rid) if rid is not None else None,
        "projectCode": _clean_str(project_code),
        "sampleNo": _clean_str(sample_no),
        "sampleName": _clean_str(
            record.get("witness_material_name") or _cj(record, "material_name")
        ),
        "sampleSpec": _opt_str(
            record.get("witness_material_spec") or _cj(record, "material_spec")
        ),
        "sampleQuantity": _opt_num(record.get("witness_quantity") or _cj(record, "quantity")),
        "unit": _opt_str(record.get("witness_unit") or _cj(record, "unit")),
        "samplingLocation": _opt_str(record.get("section")),
        "samplingDate": _fmt_date(
            record.get("record_date") or _cj(record, "sample_date")
        ),
        "witnessPersonId": _opt_str(witness_person_id or user_code),
        "witnessPerson": _clean_str(witness_person),
        "testReportNo": _opt_str(record.get("witness_cert_no") or _cj(record, "cert_no")),
        "testResult": _yn_result(_cj(record, "test_result")),
        "photoUrls": _photos(photo_urls, public_file_url),
        "status": _status_of(record),
        "createdTime": _fmt_datetime(created_time),
        "updatedTime": _fmt_datetime(updated_time),
    }
    payload = _emit(payload)
    _check_required(payload, _COMMON_REQUIRED + (
        "sampleNo", "sampleName", "samplingDate", "witnessPerson",
    ), "021")
    return payload


def map_sup025_quality_hazard(
    record: dict[str, Any],
    *,
    project_code: str,
    enterprise_code: str,
    officer_user_code: str,
    officer_user_name: str,
    update_code: str | None = None,
    project_name: str | None = None,
    photo_urls: list[str] | None = None,
    public_file_url: Callable[[str], str] | None = None,
    created_time: Any = None,
    updated_time: Any = None,
) -> dict[str, Any]:
    """质量问题记录（ZL_HAZARD_RECTIFY），本地 QualityHazard。

    平台必填：`id` / `projectCode` / `enterpriseCode` / `officerUserCode` /
    `hazardDate` / `hazardNo` / `hazardType` / `hazardLevel` / `hazardDesc` /
    `hazardLocation` / `rectifyRequirements` / `rectifyDeadline` /
    `rectifyStatus` / `createdTime` / `updatedTime`。
    - 参数全部关键字传入：`project_code` 与 `enterprise_code` 混用位置参数会把
      企业编码塞进项目编码，故强制 keyword-only。
    - `enterpriseCode` 由 router 取参建树监理节点，不在本函数猜。
    - `rectifyStatus` 平台口径是中文枚举（待整改/整改中/已整改），不是 013 的英文状态。
    - `photoUrls` 平台口径是英文逗号拼接的字符串，不是 JSON 数组。
    - 文档字段表没有 `status` / `relatedHazards`，不推。
    """
    rid = record.get("id")
    status_local = _clean_str(record.get("rectify_status") or record.get("status"))
    rectify_status = _QUALITY_RECTIFY_STATUS_MAP.get(status_local)
    if rectify_status not in _RECTIFY_STATUSES:
        # 「驳回整改」等中间态映射到整改中；映射不到就不猜，交给必填校验拒推。
        rectify_status = None
    payload: dict[str, Any] = {
        "id": str(rid) if rid is not None else None,
        "hazardCode": _opt_str(update_code),  # 更新时必填，首推不传
        "projectCode": _clean_str(project_code),
        "projectName": _opt_str(project_name),
        "enterpriseCode": _clean_str(enterprise_code),
        "patrolCode": _opt_str(record.get("patrol_code")),
        "officerUserCode": _opt_str(officer_user_code or record.get("officer_user_code")),
        "officerUserName": _opt_str(
            officer_user_name or record.get("officer_user_name")
        ),
        "recordParty": _opt_num(record.get("record_party")),
        "hazardDate": _fmt_date(record.get("hazard_date")),
        "hazardNo": _opt_str(record.get("hazard_no")),
        "hazardType": _opt_str(record.get("hazard_type")),
        "hazardLevel": _hazard_level(record.get("hazard_level")),
        "hazardDesc": _opt_str(record.get("hazard_desc")),
        "problemClause": list(record.get("problem_clause") or []),
        "aiRecogResult": _opt_str(record.get("ai_recog_result")),
        "aiAppCode": _opt_str(record.get("ai_app_code")),
        "hazardLocation": _opt_str(record.get("hazard_location")),
        "photoUrls": _csv_urls(photo_urls, public_file_url),
        "rectifyRequirements": _opt_str(record.get("rectify_requirements")),
        "rectifyDeadline": _fmt_date(record.get("rectify_deadline")),
        "responsibleUnit": _opt_str(record.get("responsible_unit")),
        "responsibleEnterpriseCode": _opt_str(record.get("responsible_enterprise_code")),
        "responsibleUser": _opt_str(record.get("responsible_user")),
        "responsibleUserCode": _opt_str(record.get("responsible_user_code")),
        "rectifyStatus": rectify_status,
        "reviewResult": _opt_str(record.get("review_result")),
        "returnReason": _opt_str(record.get("return_reason")),
        "rectifyNoticeSelfCode": _opt_str(record.get("rectify_notice_self_code")),
        "createdTime": _fmt_datetime(created_time or record.get("created_at")),
        "updatedTime": _fmt_datetime(updated_time or record.get("updated_at")),
    }
    payload = _emit(payload)
    # 025 不用 _COMMON_REQUIRED：文档没有 `status` 字段，状态列是中文 `rectifyStatus`。
    _check_required(payload, (
        "id", "projectCode", "enterpriseCode", "officerUserCode",
        "hazardDate", "hazardNo", "hazardType", "hazardLevel", "hazardDesc",
        "hazardLocation", "rectifyRequirements", "rectifyDeadline",
        "rectifyStatus", "createdTime", "updatedTime",
    ), "025")
    return payload
