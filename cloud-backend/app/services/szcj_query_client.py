"""穗建通数据查询客户端（GET /tenantgz/e-api/ods/query/...）。

平台 10 个查询接口的首批 3 个（2026-11-26 实时拉取的文档）：
    hazard_record   GET e-api/ods/query/hazard_record          安全隐患记录
    quality_record  GET e-api/ods/query/zl_hazard_rectify      质量问题记录
    notice          GET e-api/ods/query/zl_rectify_notice      监理通知单

契约：
- 请求头只要 Authorization: Bearer + appCode（查询文档未要求 X-Data-Source）。
- 请求参数 projectCode 必填；srcId / code 精确筛选；pageNum/pageSize 分页；
  orderBy/order 排序；其余推送字段可作等值筛选（驼峰）。
- 响应 data = {total, totalPage, pageNum, pageSize, list}；列表里的平台编码
  字段名按实体不同（见 QUERY_CODE_FIELDS），与推送响应 data.code 等价。

凭证/OAuth2/重试口径直接复用 szcj_push_client，避免两套 token 缓存漂移。
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.services.szcj_push_client import (
    _RETRY_DELAYS,
    _RETRYABLE_STATUS,
    _fetch_token,
    _get_token,
    _invalidate_token,
    _require_config,
    _token_expired,
    _token_hints,
)

logger = logging.getLogger(__name__)

_QUERY_PREFIX = "/tenantgz/e-api/ods/query"
# 参建信息走 e-api/share（不是 ods/query）：路径参数 projectCode，不分页
_PROJECT_DETAIL_PREFIX = "/tenantgz/e-api/share/project/detail"

QUERY_ENDPOINTS = {
    "hazard_record": "hazard_record",
    "quality_record": "zl_hazard_rectify",
    "notice": "zl_rectify_notice",
    # 整改回复链 + 安全联系单（2026-11-27 补齐）
    "notice_reply": "zl_rectify_notice_reply",
    "hazard_reply": "hazard_rectify_reply",
    "quality_reply": "zl_hazard_rectify_reply",
    "hazard_reply_form": "hazard_rectify_reply_form",
    "contact_sheet": "contact_sheet",
    "project_detail": "",          # 特殊：路径参数，见 query_project_detail()
}
QUERY_LABELS = {
    "hazard_record": "安全隐患记录",
    "quality_record": "质量问题记录",
    "notice": "监理通知单",
    "notice_reply": "监理通知回复单",
    "hazard_reply": "隐患整改回复",
    "quality_reply": "质量整改回复",
    "hazard_reply_form": "整改通知回复",
    "contact_sheet": "安全监理工作联系单",
    "project_detail": "项目参建信息",
}
# 查询列表中的平台编码字段（= 推送响应的 data.code），供回写定位码使用
QUERY_CODE_FIELDS = {
    "hazard_record": "hazardCode",
    "quality_record": "hazardCode",
    "notice": "noticeCode",
    "notice_reply": "replyCode",
    "hazard_reply": "replyCode",
    "quality_reply": "replyCode",
    "hazard_reply_form": "replyCode",
    "contact_sheet": "contactCode",
    "project_detail": "",
}
# 回写 szcj_push_codes 时使用的内部键；对应的推送接口已接入，用真实 SUP 编码，
# 便于查询回填的定位码与推送发放的定位码落在同一条 (sup_code, record_id) 上。
QUERY_SUP_CODES = {
    "hazard_record": "013",
    "quality_record": "025",
    "notice": "026",
    "notice_reply": "033",
    "hazard_reply": "031",
    "quality_reply": "032",
    "hazard_reply_form": "030",
    "contact_sheet": "036",
    "project_detail": "PRJ",
}
# 本企业（监理单位）在参建树中的角色：供应商/施工/总包三家必填 enterpriseCode，
# 一律取本项目「监理」节点的企业编码，不猜、不回退到施工总包。
SUPERVISION_ENTERPRISE_TYPE = "SUPERVISION"
_RESERVED_PARAMS = {
    "projectCode", "srcId", "code", "pageNum", "pageSize", "orderBy", "order",
}


@dataclass
class QueryResult:
    ok: bool
    total: int = 0
    page_num: int = 1
    page_size: int = 20
    items: list[dict[str, Any]] = field(default_factory=list)
    http_status: int = 0
    response: dict[str, Any] = field(default_factory=dict)
    attempts: int = 0
    error: str = ""


def platform_code(kind: str, item: dict[str, Any]) -> str:
    """从查询列表中取平台编码；未查到返回空串（不猜）。"""
    name = QUERY_CODE_FIELDS.get(kind) or ""
    return str(item.get(name) or "").strip() if name else ""


def supervision_enterprise(project_detail: dict[str, Any]) -> dict[str, str]:
    """从参建信息 `data` 中取本监理单位企业节点 → {code, name}，未入档返回空串。

    只认 `enterpriseType` 含 `SUPERVISION` 的节点（多重角色用逗号拼接）；
    平台允许未入档企业编码为空，此时返回空串让调用方拒推，不拿错误企业顶替。
    """
    for node in (project_detail or {}).get("participatingTree") or []:
        if not isinstance(node, dict):
            continue
        roles = str(node.get("enterpriseType") or "")
        if SUPERVISION_ENTERPRISE_TYPE in [r.strip() for r in roles.split(",")]:
            return {
                "code": str(node.get("enterpriseCode") or "").strip(),
                "name": str(node.get("enterpriseName") or "").strip(),
            }
    return {"code": "", "name": ""}


async def query_project_detail(
    project_code: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> QueryResult:
    """项目参建信息（`GET e-api/share/project/detail/{projectCode}`）。

    与分页查询共用 token/重试口径；结果放在 `QueryResult.response["data"]`，
    `items` 为参建企业节点列表（participatingTree），`total` = 企业节点数。
    凭证缺失抛 PushNotConfiguredError，契约错误抛 ValueError。
    """
    code = str(project_code or "").strip()
    if not code:
        raise ValueError("projectCode 必填（路径参数）")

    base, app_code, client_id, client_secret = _require_config()
    url = f"{base}{_PROJECT_DETAIL_PREFIX}/{code}"
    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0))
    attempts = 0
    last_error = ""
    token_refreshed = False
    try:
        token = await _get_token(base, client_id, client_secret, http_client)
        for delay in (None, *_RETRY_DELAYS):
            if delay is not None:
                await asyncio.sleep(delay)
            attempts += 1
            headers = {"Authorization": f"Bearer {token}"}
            try:
                resp = await http_client.get(url, headers=headers)
            except httpx.HTTPError as exc:
                last_error = f"网络错误：{exc}"
                logger.warning("穗建通参建信息查询网络错误（第 %s 次）：%s", attempts, exc)
                continue
            body: dict[str, Any] = {}
            try:
                body = resp.json() if resp.content else {}
            except ValueError:
                last_error = f"响应非 JSON（HTTP {resp.status_code}）：{resp.text[:200]}"
                if resp.status_code in _RETRYABLE_STATUS:
                    continue
                return QueryResult(ok=False, http_status=resp.status_code,
                                   attempts=attempts, error=last_error)
            if _token_expired(body, resp.status_code) and not token_refreshed and client_id:
                token_refreshed = True
                _invalidate_token(base, client_id)
                attempts -= 1
                try:
                    token = await _fetch_token(base, client_id, client_secret, http_client)
                except Exception as exc:  # noqa: BLE001
                    return QueryResult(ok=False, http_status=resp.status_code,
                                       response=body, attempts=attempts + 1, error=str(exc))
                continue
            if resp.status_code in _RETRYABLE_STATUS:
                last_error = f"HTTP {resp.status_code}：{body}"
                logger.warning("穗建通参建信息查询可重试状态（第 %s 次）：%s", attempts, last_error)
                continue
            if resp.status_code >= 400:
                return QueryResult(
                    ok=False, http_status=resp.status_code, response=body, attempts=attempts,
                    error=_token_hints(f"HTTP {resp.status_code}：{body.get('msg') or body}"),
                )
            if body.get("code") != 0:
                return QueryResult(
                    ok=False, http_status=resp.status_code, response=body, attempts=attempts,
                    error=f"穗建通参建信息查询业务拒绝（code={body.get('code')}）："
                          f"{_token_hints(body.get('msg'))}",
                )
            data = body.get("data") or {}
            tree = data.get("participatingTree")
            nodes = [n for n in (tree or []) if isinstance(n, dict)] if isinstance(tree, list) else []
            return QueryResult(
                ok=True, total=len(nodes), items=nodes,
                http_status=resp.status_code, response=body, attempts=attempts,
            )
        return QueryResult(ok=False, attempts=attempts,
                           error=f"重试 {attempts} 次后仍失败：{last_error}")
    finally:
        if owns_client:
            await http_client.aclose()


async def query_records(
    kind: str,
    *,
    project_code: str,
    src_id: str | None = None,
    code: str | None = None,
    page_num: int = 1,
    page_size: int = 20,
    order_by: str | None = None,
    order: str | None = None,
    filters: dict[str, Any] | None = None,
    client: httpx.AsyncClient | None = None,
) -> QueryResult:
    """分页查询已推送记录；失败收敛进 QueryResult，凭证缺失抛 PushNotConfiguredError。"""
    if kind not in QUERY_ENDPOINTS:
        raise ValueError(
            f"未知查询接口：{kind}"
            f"（可选 {', '.join(k for k in QUERY_ENDPOINTS if k != 'project_detail')}；"
            "project_detail 请用 query_project_detail()）"
        )
    endpoint = QUERY_ENDPOINTS[kind]
    if not endpoint:
        raise ValueError("project_detail 不分页，请用 query_project_detail()")
    if not str(project_code or "").strip():
        raise ValueError("projectCode 必填（数据权限控制参数）")

    try:
        page_num = max(1, int(page_num))
        page_size = min(200, max(1, int(page_size)))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"pageNum/pageSize 非法：{exc}") from exc

    params: dict[str, Any] = {
        "projectCode": str(project_code).strip(),
        "pageNum": page_num,
        "pageSize": page_size,
    }
    for key, value in (
        ("srcId", src_id), ("code", code), ("orderBy", order_by), ("order", order),
    ):
        if value not in (None, ""):
            params[key] = value
    for key, value in (filters or {}).items():
        if key not in _RESERVED_PARAMS and value not in (None, ""):
            params[key] = value   # 任意推送字段均可作等值筛选

    base, app_code, client_id, client_secret = _require_config()
    url = f"{base}{_QUERY_PREFIX}/{endpoint}"
    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0))
    attempts = 0
    last_error = ""
    token_refreshed = False
    try:
        token = await _get_token(base, client_id, client_secret, http_client)
        for delay in (None, *_RETRY_DELAYS):
            if delay is not None:
                await asyncio.sleep(delay)
            attempts += 1
            headers = {"Authorization": f"Bearer {token}", "appCode": app_code}
            try:
                resp = await http_client.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                last_error = f"网络错误：{exc}"
                logger.warning("穗建通查询网络错误（第 %s 次）%s: %s", attempts, kind, exc)
                continue
            body: dict[str, Any] = {}
            try:
                body = resp.json() if resp.content else {}
            except ValueError:
                last_error = f"响应非 JSON（HTTP {resp.status_code}）：{resp.text[:200]}"
                if resp.status_code in _RETRYABLE_STATUS:
                    continue
                return QueryResult(ok=False, http_status=resp.status_code,
                                   attempts=attempts, error=last_error)
            if _token_expired(body, resp.status_code) and not token_refreshed and client_id:
                token_refreshed = True
                _invalidate_token(base, client_id)
                attempts -= 1   # token 重放不算业务重试
                try:
                    token = await _fetch_token(base, client_id, client_secret, http_client)
                except Exception as exc:  # PushRejectedError 等
                    return QueryResult(ok=False, http_status=resp.status_code,
                                       response=body, attempts=attempts + 1, error=str(exc))
                continue
            if resp.status_code in _RETRYABLE_STATUS:
                last_error = f"HTTP {resp.status_code}：{body}"
                logger.warning("穗建通查询可重试状态（第 %s 次）%s: %s", attempts, kind, last_error)
                continue
            if resp.status_code >= 400:
                return QueryResult(
                    ok=False, http_status=resp.status_code, response=body,
                    attempts=attempts,
                    error=_token_hints(f"HTTP {resp.status_code}：{body.get('msg') or body}"),
                )
            if body.get("code") != 0:
                return QueryResult(
                    ok=False, http_status=resp.status_code, response=body, attempts=attempts,
                    error=f"穗建通查询业务拒绝（code={body.get('code')}）："
                          f"{_token_hints(body.get('msg'))}",
                )
            data = body.get("data") or {}
            rows = data.get("list") or []
            items = [row for row in rows if isinstance(row, dict)]
            try:
                total = int(data.get("total") or 0)
                got_page = int(data.get("pageNum") or page_num)
                got_size = int(data.get("pageSize") or page_size)
            except (TypeError, ValueError):
                total, got_page, got_size = 0, page_num, page_size
            return QueryResult(
                ok=True, total=total, page_num=got_page, page_size=got_size,
                items=items, http_status=resp.status_code, response=body, attempts=attempts,
            )
        return QueryResult(ok=False, attempts=attempts,
                           error=f"重试 {attempts} 次后仍失败：{last_error}")
    finally:
        if owns_client:
            await http_client.aclose()
