"""穗建通数据采集推送客户端（SUP-001 起步）。

职责边界（与 mapper 分工）：
- ``szcj_sup001_mapper``：纯函数，记录 dict → 请求体；不碰 DB、不发 HTTP。
- 本模块：OAuth2 取 token + HTTP 发送 + 重试 + 幂等判定 + 配置闸门。
  不发猜的请求——凭证任一缺失直接 ``PushNotConfiguredError``。

对接契约（《软件公司数据接口调用操作手册 v1.0》，2026-11 确认）：

  Token（OAuth2 client_credentials）：
      POST {base}/auth/oauth2/token?grant_type=client_credentials&scope=server
      Authorization: Basic base64(client_id:client_secret)
      响应 data.accessToken.tokenValue 即 Bearer 值；手册未给有效期字段
      （仅称「有效期通常较短」），按保守 20 分钟缓存，401 即刻作废重取。

  推送（21 类通用）：
      POST {base}/tenantgz/e-api/ods/push/{标识}
      Headers: Authorization: Bearer {token} / appCode / X-Data-Source: jlt
      Body: {"data": {...}}
      code==0 即成功；data.status 为 INSERT/UPDATE/DUPLICATE_INSERT/DUPLICATE_UPDATE，
      DUPLICATE_* 是幂等重推（不算失败）。

  环境基址：测试-1 http://183.6.48.123:30282 / 测试-2 http://183.6.48.123:30284 /
  正式 http://sjt.gz-szcj.com:8000/sjzt-center（同一基址下挂 /auth 与 /tenantgz）。

重试口径：网络错误/5xx/429 退避重试（0.5s/1s/2s）；token 失效（HTTP 401 或
msg 含「无法识别当前租户」）先作废缓存重取 token 重放一次（不计退避次数）；
其余 4xx 业务拒绝不重试（重试也不会好，且可能重复写入）。幂等键 = 监理通
记录 id，穗建通按 srcId 去重。

``SZCJ_BEARER_TOKEN`` 保留为直填兜底（调试/应急手工灌 token），配了就跳过
OAuth2；生产常规路径是 client_id/client_secret 动态取。
"""
from __future__ import annotations

import asyncio
import base64
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import settings
from app.services.szcj_field_converters import project_code_for

logger = logging.getLogger(__name__)

# X-Data-Source 是文档里唯一确认的固定头（jlt = 监理通）
_DATA_SOURCE = "jlt"
_PUSH_PREFIX = "/tenantgz/e-api/ods/push"
_TOKEN_PATH = "/auth/oauth2/token"

_RETRYABLE_STATUS = {429, 502, 503, 504}
_RETRY_DELAYS = (0.5, 1.0, 2.0)

# 手册没给 token 有效期字段（响应里只有 tokenValue/tokenType），只说「较短」。
# 按常见 OAuth2 30 分钟口径打七折，缓存 20 分钟；命中 401/租户无法识别立即作废。
_TOKEN_TTL = 20 * 60

# 手册 §6.2 错误表 → 运营动作映射（透传给调用方，别让用户对着裸 msg 猜）
_ERROR_HINTS: tuple[tuple[str, str], ...] = (
    ("缺少应用标识头", "请求头未带 appCode（本应客户端自动带，检查 appCode 配置）"),
    ("应用不存在", "appCode 错误或应用未开通，联系穗建通运营确认应用编码及状态"),
    ("应用已过期", "应用超过有效期，联系穗建通运营续期"),
    ("无法识别当前租户", "token 失效，客户端已自动重取；持续报错则检查 client_id/client_secret"),
    ("接口未配置数据权限", "该接口未在运营端配置，联系穗建通运营配置接口"),
    ("接口已关闭", "接口关联场景未配置，联系穗建通运营启用接口"),
    ("未开通该接口场景角色", "申请应用时漏勾场景（工程监理等），运营端审核后无法自行补充，需联系运营配置场景"),
    ("缺少数据权限参数", "请求缺少企业编码/项目编码等，检查本地项目编码映射"),
    ("企业不存在", "企业编码错误，确认编码"),
    ("企业数据未在当前应用开通", "有授权书但数据控制未开通，联系数据持有方重新授权或确认"),
    ("授权书已过期", "关联授权书已过期，联系数据持有方（项目方/企业方）续期"),
    ("授权书已撤回", "授权书被数据授权方撤回，联系数据持有方重新授权"),
)


class PushNotConfiguredError(RuntimeError):
    """穗建通凭证未配置（base_url / appCode / client_id+secret 或直填 token 缺失）。"""


class PushRejectedError(RuntimeError):
    """穗建通明确拒绝（4xx / code!=0 且非幂等重推）。重试无意义。"""


@dataclass
class PushResult:
    ok: bool
    status: str = ""            # INSERT / UPDATE / DUPLICATE_* / ""（未发送）
    http_status: int = 0
    response: dict = field(default_factory=dict)
    attempts: int = 0
    error: str = ""

    @property
    def platform_code(self) -> str:
        """平台发放的更新定位码（响应 `data.code`），无则空串。"""
        return str((self.response.get("data") or {}).get("code") or "").strip()

    @property
    def platform_src_id(self) -> str:
        """平台侧主键 `data.srcId`，仅作排查留痕。"""
        return str((self.response.get("data") or {}).get("srcId") or "").strip()


# token 内存缓存：{(base, client_id): (token, expire_ts)}。
# 进程级即可——多 worker 各自缓存，作废靠 401 自愈，无需分布式协同。
_token_cache: dict[tuple[str, str], tuple[str, float]] = {}


def _reset_token_cache() -> None:
    """清空 token 缓存（测试用）。"""
    _token_cache.clear()


def _token_hints(msg: str) -> str:
    """手册 §6.2 错误文案 → 排查提示（无命中返回原 msg）。"""
    text = str(msg or "")
    for needle, hint in _ERROR_HINTS:
        if needle in text:
            return f"{text}（{hint}）"
    return text


def _require_config() -> tuple[str, str, str, str]:
    """配置闸门：base_url/appCode 必填；token 来源二选一（直填或 client 凭证）。

    Returns:
        (base, app_code, client_id, client_secret)——直填 token 模式下后两项为空串。
    """
    base = (settings.szcj_push_base_url or "").strip().rstrip("/")
    app_code = (settings.szcj_app_code or "").strip()
    static_token = (settings.szcj_bearer_token or "").strip()
    client_id = (settings.szcj_client_id or "").strip()
    client_secret = (settings.szcj_client_secret or "").strip()

    missing = [
        name for name, v in (
            ("SZCJ_PUSH_BASE_URL", base), ("SZCJ_APP_CODE", app_code),
        ) if not v
    ]
    if not static_token and not (client_id and client_secret):
        missing.append("SZCJ_CLIENT_ID/SZCJ_CLIENT_SECRET（或直填 SZCJ_BEARER_TOKEN）")
    if missing:
        raise PushNotConfiguredError(
            f"穗建通凭证未配置：{', '.join(missing)}（联系穗建通下发后填 env）"
        )
    return base, app_code, client_id, client_secret


async def _fetch_token(base: str, client_id: str, client_secret: str,
                       http_client: httpx.AsyncClient) -> str:
    """OAuth2 client_credentials 取 token（手册 §4）。失败抛 PushRejectedError。

    响应里没有 expires_in 字段（只有 data.accessToken.tokenValue/tokenType），
    缓存有效期按 _TOKEN_TTL 保守估计。
    """
    url = f"{base}{_TOKEN_PATH}"
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    headers = {
        "Authorization": f"Basic {basic}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    try:
        resp = await http_client.post(
            url, params={"grant_type": "client_credentials", "scope": "server"},
            headers=headers,
        )
    except httpx.HTTPError as exc:
        raise PushRejectedError(f"获取穗建通 token 网络错误：{exc}") from exc
    body: dict = {}
    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        body = {}
    if resp.status_code != 200 or body.get("code") != 0:
        msg = body.get("msg") or f"HTTP {resp.status_code}"
        raise PushRejectedError(
            f"获取穗建通 token 失败（检查 client_id/client_secret）：{msg}"
        )
    data = body.get("data") or {}
    token = str(((data.get("accessToken") or {}).get("tokenValue")) or "")
    if not token:
        raise PushRejectedError(
            f"穗建通 token 响应缺 tokenValue（data.accessToken）：{body}"
        )
    _token_cache[(base, client_id)] = (token, time.monotonic() + _TOKEN_TTL)
    return token


async def _get_token(base: str, client_id: str, client_secret: str,
                     http_client: httpx.AsyncClient) -> str:
    """取 Bearer 值：直填 token 优先（调试兜底），否则 OAuth2 带缓存。"""
    static_token = (settings.szcj_bearer_token or "").strip()
    if static_token:
        return static_token
    cached = _token_cache.get((base, client_id))
    if cached and cached[1] > time.monotonic() + 30:
        return cached[0]
    return await _fetch_token(base, client_id, client_secret, http_client)


def _invalidate_token(base: str, client_id: str) -> None:
    _token_cache.pop((base, client_id), None)


def _token_expired(body: dict, http_status: int) -> bool:
    """token 失效判定：401 或手册口径「无法识别当前租户」（§6.2/§9.1）。"""
    if http_status == 401:
        return True
    return "无法识别当前租户" in str(body.get("msg") or "")


async def push_payload(
    endpoint: str,
    payload: dict[str, Any],
    *,
    client: httpx.AsyncClient | None = None,
) -> PushResult:
    """推送一个已映射好的请求体到指定采集接口（如 ``supervision/supervisor_patrol``）。

    凭证缺失 → PushNotConfiguredError（调用方据 needs_more 类似口径提示运营配置）；
    token 失效 → 作废缓存重取重放一次；网络错误/5xx/429 → 退避重试 3 次；
    4xx/code!=0 → 失败收敛进 result（不抛，调用方按 ok 处置）。

    payload 兼容两种形态：已是 ``{"data": {...}}``（001 mapper 产物）原样发送；
    裸 dict（002/003/005/006/007/012 批量 mapper 产物）统一包裹成 ``{"data": ...}``——
    手册 21 类接口的 body 全部是 data 包裹结构，收口在发送前一处。
    """
    if "data" not in payload:
        payload = {"data": payload}
    base, app_code, client_id, client_secret = _require_config()
    url = f"{base}{_PUSH_PREFIX}/{endpoint.lstrip('/')}"
    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0))
    attempts = 0
    last_error = ""
    token_refreshed = False   # token 只主动重取一次，防止凭证错误死循环
    try:
        token = await _get_token(base, client_id, client_secret, http_client)
        for delay in (None, *_RETRY_DELAYS):
            if delay is not None:
                await asyncio.sleep(delay)
            attempts += 1
            headers = {
                "Authorization": f"Bearer {token}",
                "appCode": app_code,
                "X-Data-Source": _DATA_SOURCE,
                "Content-Type": "application/json",
            }
            try:
                resp = await http_client.post(url, headers=headers, json=payload)
            except httpx.HTTPError as exc:  # 网络层：连不上/超时/断流
                last_error = f"网络错误：{exc}"
                logger.warning("穗建通推送网络错误（第 %s 次）%s: %s", attempts, endpoint, exc)
                continue
            body: dict = {}
            try:
                body = resp.json() if resp.content else {}
            except ValueError:
                last_error = f"响应非 JSON（HTTP {resp.status_code}）：{resp.text[:200]}"
                if resp.status_code in _RETRYABLE_STATUS:
                    continue
                return PushResult(ok=False, status="", http_status=resp.status_code,
                                  attempts=attempts, error=last_error)
            if _token_expired(body, resp.status_code) and not token_refreshed \
                    and client_id:
                # token 失效：作废缓存，重取重放一次（不计退避）
                token_refreshed = True
                _invalidate_token(base, client_id)
                logger.info("穗建通 token 失效，重取后重放 %s（第 %s 次尝试）", endpoint, attempts)
                attempts -= 1   # token 重放不算业务重试
                try:
                    token = await _fetch_token(base, client_id, client_secret, http_client)
                except PushRejectedError as exc:
                    return PushResult(ok=False, status="", http_status=resp.status_code,
                                      response=body, attempts=attempts + 1,
                                      error=str(exc))
                continue
            if resp.status_code in _RETRYABLE_STATUS:
                last_error = f"HTTP {resp.status_code}：{body}"
                logger.warning("穗建通推送可重试状态（第 %s 次）%s: %s", attempts, endpoint, last_error)
                continue
            if resp.status_code >= 400:
                return PushResult(ok=False, status="", http_status=resp.status_code,
                                  response=body, attempts=attempts,
                                  error=_token_hints(f"HTTP {resp.status_code}：{body.get('msg') or body}"))
            code = body.get("code")
            status = str((body.get("data") or {}).get("status") or "")
            if code == 0:
                return PushResult(ok=True, status=status or "OK",
                                  http_status=resp.status_code, response=body, attempts=attempts)
            # code != 0：业务拒绝。DUPLICATE_* 已被 code==0 分支吃掉，这里只剩真拒绝。
            return PushResult(ok=False, status=status, http_status=resp.status_code,
                              response=body, attempts=attempts,
                              error=f"穗建通业务拒绝（code={code}）：{_token_hints(body.get('msg'))}")
        return PushResult(ok=False, status="", attempts=attempts,
                          error=f"重试 {attempts} 次后仍失败：{last_error}")
    finally:
        if owns_client:
            await http_client.aclose()


async def push_sup001(
    record: dict[str, Any],
    *,
    project_code: str,
    user_name: str,
    user_code: str | None = None,
    update_code: str | None = None,
    photo_urls: list[str],
    created_time: Any,
    updated_time: Any,
    content_type: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> PushResult:
    """巡视记录一键推送（映射 + 发送）。

    MissingRequiredError 会原样抛出（数据不齐是调用方的责任，不算网络失败）；
    其余失败都收敛进 PushResult，调用方按 ok 字段处置。
    """
    from app.services.szcj_sup001_mapper import map_sup001

    payload = map_sup001(
        record,
        project_code=project_code,
        user_name=user_name,
        user_code=user_code,
        update_code=update_code,
        photo_urls=photo_urls,
        created_time=created_time,
        updated_time=updated_time,
        content_type=content_type,
    )
    return await push_payload("supervision/supervisor_patrol", payload, client=client)
