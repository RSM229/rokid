"""穗建通数据采集公共字段转换器（projectCode / userCode / 时间 / 状态 / 照片）。

平台 43 篇文档（2026-11-26 从数据开放平台实时拉取）里反复出现的字段口径，
集中在这里实现一次，供 router 与所有 szcj_*_mapper 复用。新接接口时只写业务
字段映射，不再各自重复拼 URL / 转时间 / 猜状态。

职责边界：
- 纯函数，不碰 DB、不发 HTTP、不猜业务值。
- 缺值返回空串 / 空列表，由调用方按「必填缺失就拒收」的既有口径决定是否上报，
  不用占位值污染数据中台。
- userCode 遵循统一待办中心同一套口径（szjt_user_code 优先，否则 UC+userId）。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable

from app.config import settings
from app.models.work_record import WorkRecordStatus
from app.services.szjt_sso_client import derive_user_code


# ---------------------------------------------------------------------------
# projectCode：本地项目 id → 穗建通 PRJ2026…
# ---------------------------------------------------------------------------

def project_code_for(project_id: int | None) -> str:
    """本地项目 id → 穗建通项目编码。未映射返回空串，调用方决定拒收。"""
    if project_id is None:
        return ""
    return str(settings.szcj_project_codes.get(str(project_id), "") or "").strip()


# ---------------------------------------------------------------------------
# userCode：User ORM → 数据中台用户编码
# ---------------------------------------------------------------------------

def user_code_for(user: Any) -> str:
    """取穗建通 userCode：显式存储值优先，否则按 UC+userId 派生。

    两者都空时返回空串（调用方应拒推并提示先完成穗建通登录关联），
    不在这里抛异常，避免把「数据不齐」混成「网络失败」。
    """
    stored = str(getattr(user, "szjt_user_code", "") or "").strip()
    uid = str(getattr(user, "platform_user_id", "") or "").strip()
    if not stored and not uid:
        return ""
    return derive_user_code(stored or None, uid or None)


# ---------------------------------------------------------------------------
# 时间：平台统一 yyyy-MM-dd / HH:mm:ss / yyyy-MM-dd HH:mm:ss
# ---------------------------------------------------------------------------

def fmt_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value or "").strip().replace("/", "-")[:10]


def fmt_time(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%H:%M:%S")
    text = str(value or "").strip()
    return text if len(text) >= 8 else text + ":00" if len(text) == 5 else text


def fmt_datetime(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value or "").strip().replace("T", " ")[:19]


def fmt_datetime_ms(value: Any) -> str:
    """平台个别接口（如安全监理日志 reviewTime）要 `yyyy-MM-dd HH:mm:ss.SSS`。"""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S.") + f"{value.microsecond // 1000:03d}"
    text = str(value or "").strip().replace("T", " ")
    if len(text) >= 23 and text[19] == ".":
        return text[:23]
    if len(text) >= 19:
        return text[:19] + ".000"
    return ""


# ---------------------------------------------------------------------------
# 状态：本地中文枚举 → 平台 1/2/3
# ---------------------------------------------------------------------------

# 1-草稿 2-已提交 3-已锁定（006/007 数值复用，语义见各 mapper 注释）
STATUS_MAP: dict[str, int] = {
    WorkRecordStatus.DRAFT.value: 1,
    WorkRecordStatus.IN_PROGRESS.value: 1,
    WorkRecordStatus.SUBMITTED.value: 2,
    WorkRecordStatus.APPROVED.value: 2,
    WorkRecordStatus.REJECTED.value: 2,
    WorkRecordStatus.ARCHIVED.value: 3,
}
DEFAULT_STATUS = 1  # 未知状态一律按草稿，不冒充已提交


def status_of(record: dict[str, Any]) -> int:
    return STATUS_MAP.get(str(record.get("status") or ""), DEFAULT_STATUS)


# ---------------------------------------------------------------------------
# 更新定位码：平台响应 data.code 发放，更新推送时按接口字段名回传
# ---------------------------------------------------------------------------
# 平台各接口字段名不同，集中列一处便于校验/文档/测试对齐。
UPDATE_CODE_FIELDS: dict[str, str] = {
    "001": "patrolRecordCode",
    "002": "stationRecordCode",
    "003": "inspectCode",
    "005": "acceptanceCode",
    "006": "dailyLogCode",
    "007": "monthlyReportCode",
    "012": "ledgerCode",
    "013": "hazardCode",    # 安全隐患记录 HAZARD_RECORD
    "014": "noticeCode",    # 安全隐患整改通知 RECTIFY_NOTICE
    "025": "hazardCode",    # 质量问题记录 ZL_HAZARD_RECTIFY
    "026": "noticeCode",    # 监理通知单 ZL_RECTIFY_NOTICE
    "027": "inspectionCode",  # 危大工程监理巡视检查 PATROL_INSPECTION_RECORD
    "028": "safetyLogCode",   # 安全监理日志 SUPERVISOR_SAFETY_LOG
    "029": "meetingCode",     # 会议纪要 SUPERVISOR_MEETING_MINUTES
    "030": "replyCode",       # 安全隐患整改通知回复 HAZARD_RECTIFY_REPLY_FORM
    "031": "replyCode",       # 安全隐患记录整改回复 HAZARD_RECTIFY_REPLY
    "032": "replyCode",       # 质量问题记录整改回复 ZL_HAZARD_RECTIFY_REPLY
    "033": "replyCode",       # 监理通知回复单 ZL_RECTIFY_NOTICE_REPLY
    "034": "orderCode",       # 工程开工令 SUPERVISOR_ENGINEERING_ORDER
    "035": "orderCode",       # 暂停施工通知 ENGINEERING_ORDER
    "036": "contactCode",     # 安全监理工作联系单 CONTACT_SHEET
    "037": "changeCode",      # 工程变更管理台账 SUPERVISOR_CHANGE_LEDGER
    "038": "weeklyReportCode",  # 施工安全监理周报 SUPERVISOR_WEEKLY_REPORT
    "039": "accidentReportCode",  # 质量事故报告
    "040": "handoverCode",      # 档案移交目录
    "042": "sealAuthCode",      # 印章授权书
    "043": "planCode",          # 监理规划
    "044": "rulesCode",         # 监理实施细则
    "045": "reviewCode",        # 机构审查表
}


# ---------------------------------------------------------------------------
# 照片：本地 /uploads/ 路径 → 公网可访问 URL
# ---------------------------------------------------------------------------

def public_file_url(path: str) -> str:
    """本地 /uploads/… → 公网 URL；已是 http(s) 原样返回。

    生产 /uploads 若是登录态受控端点，穗建通拉不到图时需改这里一处
    （换对象存储直链或开只读白名单路由）。
    """
    text = str(path or "").strip()
    if not text:
        return ""
    if text.startswith("http://") or text.startswith("https://"):
        return text
    if text.startswith("/uploads/"):
        return f"{settings.public_api_base_url.rstrip('/')}{text}"
    return text


def photo_urls(values: Any, transform: Callable[[str], str] | None = None) -> list[str]:
    """照片列表归一：过滤空值/非字符串，可选钩子转公网 URL。"""
    result = [u for u in (values or []) if isinstance(u, str) and u.strip()]
    if transform is not None:
        result = [transform(u) for u in result]
    return [u for u in result if isinstance(u, str) and u.strip()]
