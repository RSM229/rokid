# -*- coding: utf-8 -*-
"""穗建通查询客户端测试：路径/参数/请求头、编码字段、业务拒绝、token 自愈（全 mock）。"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from app.config import settings
from app.services.szcj_push_client import PushNotConfiguredError, _reset_token_cache
from app.services.szcj_query_client import (
    QUERY_CODE_FIELDS,
    QUERY_ENDPOINTS,
    platform_code,
    query_project_detail,
    query_records,
    supervision_enterprise,
)


def _configure(monkeypatch, *, token="tok", client_id="", client_secret=""):
    monkeypatch.setattr(settings, "szcj_push_base_url", "http://10.0.0.2:9000", raising=False)
    monkeypatch.setattr(settings, "szcj_app_code", "123", raising=False)
    monkeypatch.setattr(settings, "szcj_bearer_token", token, raising=False)
    monkeypatch.setattr(settings, "szcj_client_id", client_id, raising=False)
    monkeypatch.setattr(settings, "szcj_client_secret", client_secret, raising=False)
    _reset_token_cache()


@pytest.fixture(autouse=True)
def _clean_token_cache():
    _reset_token_cache()
    yield
    _reset_token_cache()


class _StubTransport(httpx.AsyncBaseTransport):
    def __init__(self, script):
        self.script = list(script)
        self.requests: list[httpx.Request] = []
        self.token_fetches = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/auth/oauth2/token"):
            self.token_fetches += 1
            return httpx.Response(200, json={
                "code": 0, "data": {"accessToken": {"tokenValue": f"TOK_{self.token_fetches}"}},
            })
        step = self.script.pop(0)
        status, body = step
        return httpx.Response(status, json=body)


def _run(coro):
    return asyncio.run(coro)


def test_unknown_kind_and_missing_project(monkeypatch):
    _configure(monkeypatch)
    with pytest.raises(ValueError, match="未知查询接口"):
        _run(query_records("nope", project_code="PRJ"))
    with pytest.raises(ValueError, match="projectCode"):
        _run(query_records("hazard_record", project_code=""))


def test_query_params_headers_and_result(monkeypatch):
    _configure(monkeypatch)
    transport = _StubTransport([(200, {
        "code": 0, "msg": "success!",
        "data": {"total": 2, "totalPage": 1, "pageNum": 1, "pageSize": 10,
                 "list": [{"hazardCode": "HZ001", "hazardStatus": "整改合格"},
                          {"hazardCode": "HZ002"}]},
    })])
    async def _go():
        async with httpx.AsyncClient(transport=transport) as hc:
            return await query_records(
                "hazard_record", project_code="PRJ2026S", src_id="88",
                page_num=1, page_size=10, filters={"hazardStatus": "整改合格", "pageNum": 99},
                client=hc,
            )
    result = _run(_go())
    assert result.ok and result.total == 2 and len(result.items) == 2
    req = transport.requests[0]
    assert req.method == "GET"
    assert req.url.path == "/tenantgz/e-api/ods/query/hazard_record"
    assert req.url.params["projectCode"] == "PRJ2026S"
    assert req.url.params["srcId"] == "88"
    assert req.url.params["pageSize"] == "10"
    assert req.url.params["hazardStatus"] == "整改合格"
    assert req.url.params["pageNum"] == "1"   # 保留参数不被 filters 覆盖
    assert req.headers["authorization"] == "Bearer tok"
    assert req.headers["appcode"] == "123"
    assert "x-data-source" not in req.headers
    assert platform_code("hazard_record", result.items[0]) == "HZ001"


@pytest.mark.parametrize("kind", [
    "hazard_record", "quality_record", "notice",
    "notice_reply", "hazard_reply", "quality_reply",
    "hazard_reply_form", "contact_sheet",
])
def test_code_field_per_kind(kind):
    field = QUERY_CODE_FIELDS[kind]
    assert QUERY_ENDPOINTS[kind]
    assert platform_code(kind, {field: "CODE-1"}) == "CODE-1"
    assert platform_code(kind, {}) == ""


EXPECTED_QUERY_PATHS = {
    "notice_reply": "zl_rectify_notice_reply",
    "hazard_reply": "hazard_rectify_reply",
    "quality_reply": "zl_hazard_rectify_reply",
    "hazard_reply_form": "hazard_rectify_reply_form",
    "contact_sheet": "contact_sheet",
}


@pytest.mark.parametrize("kind,path", EXPECTED_QUERY_PATHS.items())
def test_new_query_endpoints_map_to_platform_paths(kind, path):
    assert QUERY_ENDPOINTS[kind] == path


def test_new_query_endpoints_hit_correct_url(monkeypatch):
    """5 个新查询接口按平台路径 GET，编码字段从列表正确导出。"""
    _configure(monkeypatch)

    async def scenario():
        transport = _StubTransport([(200, {"code": 0, "data": {
            "total": 1, "pageNum": 1, "pageSize": 20,
            "list": [{"replyCode": "REPLY-1", "srcId": "S1"}],
        }})])
        async with httpx.AsyncClient(transport=transport,
                                     base_url="http://10.0.0.2:9000") as hc:
            result = await query_records(
                "notice_reply", project_code="PRJ", page_size=1, client=hc)
            assert result.ok
            assert transport.requests[0].url.path.endswith(
                "/tenantgz/e-api/ods/query/zl_rectify_notice_reply")
            assert platform_code("notice_reply", result.items[0]) == "REPLY-1"
    _run(scenario())


def test_project_detail_not_in_paged_query(monkeypatch):
    _configure(monkeypatch)
    with pytest.raises(ValueError, match="query_project_detail"):
        _run(query_records("project_detail", project_code="PRJ"))


def test_query_project_detail_and_supervision_enterprise(monkeypatch):
    _configure(monkeypatch)
    transport = _StubTransport([(200, {
        "code": 0, "msg": "操作成功",
        "data": {
            "projectInfo": {"gcbm": "2020-440100-82-01-000001-2001", "gcmc": "示例工程"},
            "participatingTree": [
                {"enterpriseCode": "ENT_GC", "enterpriseName": "示例施工总承包有限公司",
                 "enterpriseType": "GENERAL_CONTRACTOR"},
                {"enterpriseCode": "ENT_JL", "enterpriseName": "示例工程监理有限公司",
                 "enterpriseType": "SUPERVISION"},
            ],
        },
    })])
    async def _go():
        async with httpx.AsyncClient(transport=transport) as hc:
            return await query_project_detail(" PRJ2026S ", client=hc)
    result = _run(_go())
    assert result.ok and result.total == 2
    req = transport.requests[0]
    assert req.method == "GET"
    assert req.url.path == "/tenantgz/e-api/share/project/detail/PRJ2026S"
    assert req.headers["authorization"] == "Bearer tok"
    assert "appcode" not in req.headers   # 参建信息文档只要求 Bearer
    assert supervision_enterprise(result.response["data"]) == {
        "code": "ENT_JL", "name": "示例工程监理有限公司"}


def test_supervision_enterprise_multi_role_and_missing():
    tree = {"participatingTree": [
        {"enterpriseCode": "", "enterpriseName": "未入档", "enterpriseType": "SUPERVISION"},
        {"enterpriseCode": "ENT_BOTH", "enterpriseName": "兼两职",
         "enterpriseType": "GENERAL_CONTRACTOR, SUPERVISION"},
    ]}
    # 第一个监理节点未入档：返回空编码，不回退到后面的节点（不猜）
    assert supervision_enterprise(tree) == {"code": "", "name": "未入档"}
    assert supervision_enterprise({"participatingTree": [
        {"enterpriseCode": "ENT_BOTH", "enterpriseName": "兼两职",
         "enterpriseType": "GENERAL_CONTRACTOR,SUPERVISION"},
    ]})["code"] == "ENT_BOTH"
    assert supervision_enterprise({}) == {"code": "", "name": ""}


def test_query_project_detail_requires_code(monkeypatch):
    _configure(monkeypatch)
    with pytest.raises(ValueError, match="projectCode"):
        _run(query_project_detail("  "))


def test_page_size_clamped(monkeypatch):
    _configure(monkeypatch)
    transport = _StubTransport([(200, {"code": 0, "data": {"list": []}})])
    async def _go():
        async with httpx.AsyncClient(transport=transport) as hc:
            return await query_records("notice", project_code="PRJ", page_size=999, client=hc)
    assert _run(_go()).ok
    assert transport.requests[0].url.params["pageSize"] == "200"


def test_business_error_and_403(monkeypatch):
    _configure(monkeypatch)
    transport = _StubTransport([(403, {"code": 403, "msg": "无数据权限"})])
    async def _go():
        async with httpx.AsyncClient(transport=transport) as hc:
            return await query_records("notice", project_code="PRJ", client=hc)
    result = _run(_go())
    assert not result.ok and result.http_status == 403
    assert "无数据权限" in result.error


def test_token_refresh_on_401(monkeypatch):
    _configure(monkeypatch, token="", client_id="cid", client_secret="sec")
    transport = _StubTransport([
        (401, {"code": 401, "msg": "无法识别当前租户"}),
        (200, {"code": 0, "data": {"list": [{"noticeCode": "N1"}]}}),
    ])
    async def _go():
        async with httpx.AsyncClient(transport=transport) as hc:
            return await query_records("notice", project_code="PRJ", client=hc)
    result = _run(_go())
    assert result.ok and platform_code("notice", result.items[0]) == "N1"
    assert transport.token_fetches == 2
    assert transport.requests[-1].headers["authorization"] == "Bearer TOK_2"


def test_missing_credentials_raises(monkeypatch):
    monkeypatch.setattr(settings, "szcj_push_base_url", "", raising=False)
    monkeypatch.setattr(settings, "szcj_app_code", "", raising=False)
    monkeypatch.setattr(settings, "szcj_bearer_token", "", raising=False)
    monkeypatch.setattr(settings, "szcj_client_id", "", raising=False)
    monkeypatch.setattr(settings, "szcj_client_secret", "", raising=False)
    _reset_token_cache()
    with pytest.raises(PushNotConfiguredError):
        _run(query_records("notice", project_code="PRJ"))
