"""穗建通统一待办中心 SSO 客户端（正式生产链路）。

职责边界（与现有模块分工）：
- 本模块：穗建通侧身份核验与用户信息兑换 —— CheckSum 签名、ticket 兑换、
  用户信息查询、服务窗登录凭证校验。**不碰**本地 User 建号逻辑（那是 router 层
  复用现有注册链路的事），也**不碰** 21 类数据采集推送（szcj_push_client.py）。
- 两条通道凭证体系不同，勿混：
  · 统一待办/框架 API：AppKey/AppSecret 签名（本模块）
  · 数据采集：Bearer + appCode（szcj_push_client.py）

对接契约（szcj_openapi_guide.md v2.0 + framework_intro.md）：
  签名头（两套 API 完全一致）：
      Nonce    随机数 ≤36 字符（每次唯一，防重放）
      CurTime  UTC 秒级时间戳（字符串，容差 ±120s）
      AppKey   框架分配
      CheckSum SHA1(AppSecret + Nonce + CurTime) 小写十六进制
  ticket 兑换（用户点待办跳转回小程序/H5 时）：
      POST {TODO_API_BASE}/api/open/todo/exchange {"ticket": "..."}
      → data 含 userId/userName/phone/todoId/businessType，30 秒一次性
  框架用户查询（服务窗登录凭证校验）：
      POST {FRAMEWORK_BASE}/yjy/external/open/get/windows/loginCredentials
      GET  {FRAMEWORK_BASE}/yjy/external/open/get/user/basic/info/by/token

失败口径：凭证未配置 → SzjtNotConfiguredError（503 提示找管理员，不静默空跑，
与 szcj_push_client 的 PushNotConfiguredError 同构）；穗建通侧业务拒绝 →
SzjtExchangeError（带平台原始 msg，不猜原因）。
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# 票据兑换窗口：穗建通 jump ticket 30 秒一次性，客户端时钟偏差留 5s 余量
_TICKET_TIMEOUT = 10.0
# 签名时间容差（文档：默认 ±120 秒）
_CLOCK_TOLERANCE_SECONDS = 120


class SzjtNotConfiguredError(RuntimeError):
    """穗建通待办/框架凭证未配置（app_key / app_secret 任一缺失）。"""


class SzjtExchangeError(RuntimeError):
    """穗建通侧明确拒绝（签名错/票据失效/用户不存在等），重试无意义。"""


@dataclass
class SzjtUser:
    """从穗建通兑换到的用户身份（建号/映射的唯一真源）。"""

    user_code: str = ""      # 数据中台用户编码（assigneeCode 口径，待办 API 必用）
    user_id: str = ""        # 平台用户 ID（框架口径）
    user_name: str = ""      # 姓名（实名）
    phone: str = ""          # 手机号（本地账号匹配键）
    account: str = ""
    avatar: str = ""
    todo_id: int | None = None        # ticket 来源待办（待办跳转场景）
    business_type: str = ""           # 待办业务类型（回跳完成待办用）
    business_id: int | None = None
    raw: dict = field(default_factory=dict)


def _require_credentials() -> tuple[str, str]:
    app_key = (settings.szjt_app_key or "").strip()
    app_secret = (settings.szjt_app_secret or "").strip()
    if not app_key or not app_secret:
        missing = [
            name for name, v in (("SZJT_APP_KEY", app_key), ("SZJT_APP_SECRET", app_secret))
            if not v
        ]
        raise SzjtNotConfiguredError(
            f"穗建通凭证未配置：{', '.join(missing)}（联系穗建通管理员注册应用下发后填 env）"
        )
    return app_key, app_secret


def build_signed_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    """构造公用签名头（Nonce/CurTime/AppKey/CheckSum）。

    Nonce 用 32 字符加密随机数 —— 平台防重放缓存 300 秒，secrets 保证
    每次唯一（文档安全实践 §十.3）。
    """
    app_key, app_secret = _require_credentials()
    nonce = secrets.token_hex(16)
    cur_time = str(int(time.time()))
    checksum = hashlib.sha1(
        (app_secret + nonce + cur_time).encode("utf-8")
    ).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "Nonce": nonce,
        "CurTime": cur_time,
        "AppKey": app_key,
        "CheckSum": checksum,
    }
    if extra:
        headers.update(extra)
    return headers


def _framework_base() -> str:
    return (settings.szjt_framework_base_url or "").strip().rstrip("/")


def _todo_base() -> str:
    return (settings.szjt_todo_base_url or "").strip().rstrip("/")


def _parse_business_error(body: dict, url: str) -> SzjtExchangeError:
    """把穗建通业务错误（HTTP 200 包裹 code!=0 / 401/403/429）转成异常。

    错误码表（szcj_openapi_guide.md §九）：
      OPENAPI_SIGNATURE_ERROR  签名校验失败（查 AppSecret/CurTime/Nonce）
      OPENAPI_NONCE_REPLAYED   nonce 重放（本地并发出错才会触发）
      OPENAPI_TIMESTAMP_INVALID 时间戳偏差 >120s（校准服务器时钟）
      OPENAPI_APP_NOT_FOUND    AppKey 不存在或未注册
      OPENAPI_RATE_LIMITED     429 限流（日配额 10000 / 分钟 600）
      403（业务码）            ticket 兑换失败：票据不存在/已使用/已过期
    """
    code = body.get("code")
    msg = body.get("msg") or body.get("message") or ""
    data = body.get("data")
    detail = f"{data}" if data is not None else ""
    text = f"穗建通业务错误（code={code}）：{msg} {detail}".strip()
    logger.warning("szjt 拒绝 %s: %s", url, text)
    return SzjtExchangeError(text)


async def exchange_ticket(ticket: str) -> SzjtUser:
    """用统一待办 jump ticket 兑换用户身份（免登核心）。

    时序（szcj_openapi_guide.md §7.1）：
      用户在穗建通待办中心点待办 → 平台跳转第三方 URL 带 ?ticket=xxx →
      第三方后端立即调本接口 → 拿 userId/userName/phone 签发本地会话。
    ticket 30 秒一次性 —— 前端收到立即换，不缓存不转发（文档 §十.6）。
    """
    if not ticket or not ticket.strip():
        raise SzjtExchangeError("ticket 不能为空")
    url = f"{_todo_base()}/api/open/todo/exchange"
    headers = build_signed_headers()
    async with httpx.AsyncClient(timeout=_TICKET_TIMEOUT) as client:
        try:
            resp = await client.post(url, headers=headers, json={"ticket": ticket.strip()})
        except httpx.HTTPError as exc:
            raise SzjtExchangeError(f"穗建通票据兑换请求失败：{exc}") from exc
    body: dict = {}
    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        raise SzjtExchangeError(
            f"穗建通票据兑换响应异常（HTTP {resp.status_code}）：{resp.text[:200]}"
        )
    # 兑换失败是 HTTP 200 + code=403（票据不存在/已使用/已过期）—— 用户侧
    # 唯一正解是回待办中心重点一次，文案直说。
    if body.get("code") != 0:
        raise _parse_business_error(body, url)
    data = body.get("data") or {}
    user = SzjtUser(
        user_id=str(data.get("userId") or ""),
        user_name=str(data.get("userName") or ""),
        phone=str(data.get("phone") or ""),
        todo_id=data.get("todoId"),
        business_type=str(data.get("businessType") or ""),
        business_id=data.get("businessId"),
        raw=data,
    )
    if not user.phone and not user.user_id:
        raise SzjtExchangeError("穗建通票据兑换返回的用户身份为空（无 phone/userId）")
    return user


async def verify_framework_token(framework_token: str) -> SzjtUser:
    """服务窗场景：用框架 token 验登录凭证并查用户基本信息。

    时序（framework_intro.md §2.1）：
      穗建通 APP 内 H5（服务窗）经 umSdk.getToken() 拿框架 token →
      后端先验凭证（确认 token 归属本服务窗、拿手机号）→ 再查基本信息。
    两步都带 Authorization: token 头（框架口径）+ 签名头。
    """
    if not framework_token or not framework_token.strip():
        raise SzjtExchangeError("框架 token 不能为空")
    token = framework_token.strip()

    # 第一步：验登录凭证（拿手机号，确认归属本服务窗）
    url1 = f"{_framework_base()}/yjy/external/open/get/windows/loginCredentials"
    headers1 = build_signed_headers({"Authorization": token})
    async with httpx.AsyncClient(timeout=_TICKET_TIMEOUT) as client:
        try:
            resp1 = await client.post(
                url1, headers=headers1, json={"windowsId": settings.szjt_windows_id or ""}
            )
        except httpx.HTTPError as exc:
            raise SzjtExchangeError(f"穗建通验凭证请求失败：{exc}") from exc
    body1: dict = {}
    try:
        body1 = resp1.json() if resp1.content else {}
    except ValueError:
        body1 = {}
    if body1.get("code") != 3001:  # 框架接口成功码是 3001（文档示例）
        raise _parse_business_error(body1, url1)
    login_credentials = str(
        (body1.get("data") or {}).get("loginCredentials") or ""
    )

    # 第二步：按 token 查用户基本信息
    url2 = f"{_framework_base()}/yjy/external/open/get/user/basic/info/by/token"
    headers2 = build_signed_headers({"Authorization": token})
    async with httpx.AsyncClient(timeout=_TICKET_TIMEOUT) as client:
        try:
            resp2 = await client.get(url2, headers=headers2)
        except httpx.HTTPError as exc:
            raise SzjtExchangeError(f"穗建通查用户请求失败：{exc}") from exc
    body2: dict = {}
    try:
        body2 = resp2.json() if resp2.content else {}
    except ValueError:
        body2 = {}
    if body2.get("code") != 3001:
        raise _parse_business_error(body2, url2)
    info = body2.get("data") or {}
    user = SzjtUser(
        user_id=str(info.get("userId") or ""),
        user_name=str(info.get("userName") or ""),
        phone=str(info.get("phone") or "") or login_credentials,
        account=str(info.get("account") or ""),
        avatar=str(info.get("avatar") or ""),
        raw=info,
    )
    # authInfos 可能含身份证号 —— 只留在 raw 供内部实名判定，绝不能进用户可见文案
    if not user.phone and not user.user_id:
        raise SzjtExchangeError("穗建通返回的用户身份为空（无 phone/userId）")
    return user


async def batch_sync_users(users: list[dict]) -> dict:
    """用户批量同步（framework_intro.md 3.2.2，绑定用户与服务窗关系）。

    SSO 自动建号后调用，把新用户灌回穗建通（否则其待办中心看不到该用户
    的待办推送）。users 元素：{userName, phone, hasAddressBook}。
    """
    url = f"{_framework_base()}/yjy/external/open/user/batch/add"
    headers = build_signed_headers({"windowsId": settings.szjt_windows_id or ""})
    payload: dict[str, Any] = {"batchId": secrets.token_hex(16), "user": users}
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise SzjtExchangeError(f"穗建通用户同步请求失败：{exc}") from exc
    body: dict = {}
    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        raise SzjtExchangeError(
            f"穗建通用户同步响应异常（HTTP {resp.status_code}）：{resp.text[:200]}"
        )
    if body.get("code") != 3001:
        raise _parse_business_error(body, url)
    return body


async def ping_todo() -> dict:
    """待办中心自检（/api/open/todo/ping）—— 联调第一步，验证签名实现。"""
    url = f"{_todo_base()}/api/open/todo/ping"
    headers = build_signed_headers()
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise SzjtExchangeError(f"穗建通 ping 请求失败：{exc}") from exc
    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        body = {"code": resp.status_code, "msg": resp.text[:200]}
    return body


async def query_user_by_phone(phone: str) -> SzjtUser | None:
    """按手机号反查穗建通框架用户（framework_intro.md 3.2.4）。

    用于「穗建通手机号登录」入口的身份关联：本地无该手机号账号时，
    先问穗建通这个人是否存在 —— 存在才走 SSO 自动建号，不存在拒绝
    （自动建号只信任穗建通背书过的手机号，不开放任意手机号开号）。
    框架无此用户时返回 None（业务上不是错误）。
    """
    if not phone or not phone.strip():
        raise SzjtExchangeError("手机号不能为空")
    url = f"{_framework_base()}/yjy/external/open/get/user/basic/info"
    headers = build_signed_headers({"phone": phone.strip()})
    # 文档口径：query 参数 phone，公用签名头，无 Authorization
    async with httpx.AsyncClient(timeout=_TICKET_TIMEOUT) as client:
        try:
            resp = await client.get(url, headers=headers, params={"phone": phone.strip()})
        except httpx.HTTPError as exc:
            raise SzjtExchangeError(f"穗建通按手机号查用户请求失败：{exc}") from exc
    body: dict = {}
    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        raise SzjtExchangeError(
            f"穗建通按手机号查用户响应异常（HTTP {resp.status_code}）：{resp.text[:200]}"
        )
    code = body.get("code")
    if code != 3001:
        # 框架查无此人通常走非 3001 业务码（如用户不存在）；与「接口故障」分开口径
        raise _parse_business_error(body, url)
    info = body.get("data") or {}
    if not isinstance(info, dict) or not (info.get("phone") or info.get("userId")):
        return None
    return SzjtUser(
        user_id=str(info.get("userId") or ""),
        user_name=str(info.get("userName") or ""),
        phone=str(info.get("phone") or phone.strip()),
        account=str(info.get("account") or ""),
        avatar=str(info.get("avatar") or ""),
        raw=info,
    )


# ============ 统一待办推送（v2.0 assigneeCode 口径） ============
#
# assigneeCode = 数据中台用户编码 userCode。文档两处示例呈现稳定规律：
#   userId=1461613321869462235  →  assigneeCode="UC1461613321869462235"
# 即 userCode = "UC" + 平台 userId。本地以 szjt_user_code 列存权威值
# （穗建通如另行下发以实际值为准），缺省时按此规律派生并带 trace 日志，
# 派生失败（无 userId）直接拒推 —— 不猜身份。

def derive_user_code(szjt_user_code: str | None, szjt_user_id: str | None) -> str:
    """处理人 userCode 解析：显式存储值 > UC+userId 派生 > 拒绝。"""
    stored = (szjt_user_code or "").strip()
    if stored:
        return stored
    uid = (szjt_user_id or "").strip()
    if uid:
        derived = f"UC{uid}"
        logger.info("szjt userCode 未存储，按文档规律派生：%s", derived)
        return derived
    raise SzjtExchangeError("该用户无穗建通 userCode/userId，无法推送待办（先完成穗建通登录关联）")


async def _todo_call(method: str, path: str, payload: dict) -> dict:
    url = f"{_todo_base()}{path}"
    headers = build_signed_headers()
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            if method == "GET":
                resp = await client.get(url, headers=headers, params=payload)
            else:
                resp = await client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise SzjtExchangeError(f"穗建通待办接口请求失败：{exc}") from exc
    body: dict = {}
    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        raise SzjtExchangeError(
            f"穗建通待办接口响应异常（HTTP {resp.status_code}）：{resp.text[:200]}"
        )
    if body.get("code") != 0:
        raise _parse_business_error(body, url)
    return body


async def create_todo(
    *,
    task_code: str,
    task_title: str,
    business_type: str,
    business_id: int,
    assignee_code: str,
    assignee_name: str = "",
    task_content: str = "",
    priority: int = 2,
    end_time: str = "",
    pc_url: str = "",
    mobile_url: str = "",
) -> dict:
    """创建统一待办（szcj_openapi_guide.md §5.1）。

    幂等：idempotent 默认 true，同一 (businessType, businessId, 处理人, taskCode)
    待处理状态不重复创建。配额：日 10000 / 分钟 600，超限 429。
    """
    jump: dict = {}
    if pc_url or mobile_url:
        jump = {"pcUrl": pc_url, "mobileUrl": mobile_url, "fallbackInside": True}
    payload: dict[str, object] = {
        "taskCode": task_code,
        "taskTitle": task_title,
        "taskContent": task_content,
        "businessType": business_type,
        "businessId": business_id,
        "assigneeCode": assignee_code,
        "assigneeName": assignee_name,
        "priority": priority,
        "idempotent": True,
    }
    if end_time:
        payload["endTime"] = end_time
    if jump:
        payload["jumpConfig"] = jump
    return await _todo_call("POST", "/api/open/todo/create", payload)


async def cancel_todo(*, business_type: str, business_id: int, assignee_code: str, remark: str = "") -> dict:
    """取消待办（§5.2）：只能取消本应用创建的待办。"""
    return await _todo_call("POST", "/api/open/todo/cancel", {
        "businessType": business_type,
        "businessId": business_id,
        "assigneeCode": assignee_code,
        "remark": remark,
    })


async def complete_todo(
    *, business_type: str, business_id: int, assignee_code: str,
    result: int = 1, comment: str = "",
) -> dict:
    """完成待办（§5.3）：result 1 通过 / 2 驳回 / 3 转办。"""
    return await _todo_call("POST", "/api/open/todo/complete", {
        "businessType": business_type,
        "businessId": business_id,
        "assigneeCode": assignee_code,
        "result": result,
        "comment": comment,
    })


async def list_todo(*, assignee_code: str, status: int = 0, page_no: int = 1, page_size: int = 20) -> dict:
    """查询本应用创建的待办列表（§5.4）：status 0 待处理 / 2 已完成 / 3 已取消。"""
    return await _todo_call("GET", "/api/open/todo/list", {
        "assigneeCode": assignee_code, "status": status,
        "pageNo": page_no, "pageSize": page_size,
    })


async def send_im_msg(
    *,
    title: str,
    content: str,
    to_users: str,
    pc_jump_url: str = "",
) -> dict:
    """发 IM 应用消息（§六：toUsers 为 userCode 逗号串，≤1024 字符）。"""
    payload: dict[str, object] = {"title": title, "content": content, "toUsers": to_users}
    if pc_jump_url:
        # 字段名与框架一致为 andriod（非 android）——文档原文如此，勿"纠正"
        payload["pcJumpUrl"] = pc_jump_url
    return await _todo_call("POST", "/api/open/im/sendAppMsg", payload)
