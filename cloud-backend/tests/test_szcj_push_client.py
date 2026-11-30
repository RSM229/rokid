# -*- coding: utf-8 -*-
"""穗建通推送客户端测试：凭证闸门 / OAuth2 取 token / 重试 / 幂等 / 业务拒绝（全部 mock HTTP，不打真网）。"""
from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import httpx
import pytest

from app.config import settings
from app.services.szcj_push_client import (
    PushNotConfiguredError,
    PushRejectedError,
    PushResult,
    project_code_for,
    push_payload,
    push_sup001,
    _reset_token_cache,
)


def _configure(monkeypatch: pytest.MonkeyPatch, *, base="http://10.0.0.1:9000",
               app_code="123", token="", client_id="", client_secret=""):
    """OAuth2 模式（默认空 token）或直填 token 模式。"""
    monkeypatch.setattr(settings, "szcj_push_base_url", base, raising=False)
    monkeypatch.setattr(settings, "szcj_app_code", app_code, raising=False)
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
    """按预设脚本回放响应：list of (status_code, json_body) 或 'network' 抛网络错。

    token 端点（/auth/oauth2/token）固定回放成功 tokenValue=TOK_<n>，每次自增——
    供 401 刷新重放用例验证「重取后用了新 token」。
    """

    def __init__(self, script: list[Any]):
        self.script = list(script)
        self.requests: list[httpx.Request] = []
        self.token_fetches = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/auth/oauth2/token"):
            self.token_fetches += 1
            return httpx.Response(200, json={
                "code": 0, "msg": "操作成功",
                "data": {"accessToken": {"tokenValue": f"TOK_{self.token_fetches}"}},
            })
        step = self.script.pop(0) if self.script else (200, {"code": 0, "data": {"status": "INSERT"}})
        if step == "network":
            raise httpx.ConnectError("connection refused", request=request)
        status, body = step
        return httpx.Response(status, json=body)


def _run(coro):
    return asyncio.run(coro)


# ---------- 凭证闸门（OAuth2 口径） ----------

def test_missing_credentials_raises(monkeypatch):
    monkeypatch.setattr(settings, "szcj_push_base_url", "", raising=False)
    monkeypatch.setattr(settings, "szcj_app_code", "", raising=False)
    monkeypatch.setattr(settings, "szcj_bearer_token", "", raising=False)
    monkeypatch.setattr(settings, "szcj_client_id", "", raising=False)
    monkeypatch.setattr(settings, "szcj_client_secret", "", raising=False)
    _reset_token_cache()
    with pytest.raises(PushNotConfiguredError) as ei:
        _run(push_payload("supervision/supervisor_patrol", {"data": {}}))
    assert "SZCJ_PUSH_BASE_URL" in str(ei.value)


def test_partial_credentials_raises(monkeypatch):
    _configure(monkeypatch, base="", app_code="123", client_id="cid", client_secret="sec")
    with pytest.raises(PushNotConfiguredError):
        _run(push_payload("supervision/supervisor_patrol", {"data": {}}))


def test_client_id_without_secret_raises(monkeypatch):
    """client_id 配了但 secret 缺 → 同样算未配置（OAuth2 走不通）。"""
    _configure(monkeypatch, base="http://10.0.0.1:9000", app_code="123",
               client_id="cid", client_secret="")
    with pytest.raises(PushNotConfiguredError):
        _run(push_payload("supervision/supervisor_patrol", {"data": {}}))


def test_static_token_mode_still_works(monkeypatch):
    """直填 token 兜底模式：配了 SZCJ_BEARER_TOKEN 跳过 OAuth2（不打 token 端点）。"""
    _configure(monkeypatch, token="STATIC_TOK")
    transport = _StubTransport([(200, {"code": 0, "data": {"status": "INSERT"}})])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert result.ok and transport.token_fetches == 0
    assert transport.requests[0].headers["Authorization"] == "Bearer STATIC_TOK"


# ---------- OAuth2 token 流程 ----------

def test_oauth2_fetches_token_with_basic_auth(monkeypatch):
    """OAuth2 模式：先打 token 端点（Basic base64(cid:sec)，query 参数口径），
    再用返回 token 推送。请求头契约：Bearer / appCode / X-Data-Source。"""
    _configure(monkeypatch, client_id="cid", client_secret="sec")
    transport = _StubTransport([(200, {"code": 0, "data": {"status": "INSERT", "srcId": "157"}})])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 157}}, client=client))
    _run(client.aclose())
    assert result.ok and result.status == "INSERT"
    assert transport.token_fetches == 1
    token_req = transport.requests[0]
    assert str(token_req.url).startswith("http://10.0.0.1:9000/auth/oauth2/token")
    assert "grant_type=client_credentials" in str(token_req.url)
    assert "scope=server" in str(token_req.url)
    expected_basic = base64.b64encode(b"cid:sec").decode()
    assert token_req.headers["Authorization"] == f"Basic {expected_basic}"
    push_req = transport.requests[1]
    assert push_req.headers["Authorization"] == "Bearer TOK_1"
    assert push_req.headers["appCode"] == "123"
    assert push_req.headers["X-Data-Source"] == "jlt"
    assert str(push_req.url).endswith("/tenantgz/e-api/ods/push/supervision/supervisor_patrol")


def test_oauth2_token_cached_across_pushes(monkeypatch):
    """token 内存缓存：同凭证两次推送只打一次 token 端点。"""
    _configure(monkeypatch, client_id="cid", client_secret="sec")
    transport = _StubTransport([
        (200, {"code": 0, "data": {"status": "INSERT"}}),
        (200, {"code": 0, "data": {"status": "DUPLICATE_INSERT"}}),
    ])
    client = httpx.AsyncClient(transport=transport)
    r1 = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    r2 = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert r1.ok and r2.ok
    assert transport.token_fetches == 1   # 第二次复用缓存


def test_oauth2_token_fetch_failure(monkeypatch):
    """token 端点拒绝（code!=0）→ 失败抛 PushRejectedError（调用方 catch 处理）。"""
    _configure(monkeypatch, client_id="cid", client_secret="sec")

    class _TokenFailTransport(httpx.AsyncBaseTransport):
        def __init__(self):
            self.requests: list[httpx.Request] = []

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if request.url.path.endswith("/auth/oauth2/token"):
                return httpx.Response(200, json={"code": 500, "msg": "client认证失败"})
            return httpx.Response(200, json={"code": 0, "data": {"status": "INSERT"}})

    transport = _TokenFailTransport()
    client = httpx.AsyncClient(transport=transport)
    with pytest.raises(PushRejectedError) as ei:
        _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert "client认证失败" in str(ei.value)


def test_401_refreshes_token_and_retries(monkeypatch):
    """token 中途失效：401 → 作废缓存重取 → 用新 token 重放成功（attempts 不膨胀）。"""
    _configure(monkeypatch, client_id="cid", client_secret="sec")
    transport = _StubTransport([
        (401, {"code": 401, "msg": "无法识别当前租户"}),
        (200, {"code": 0, "data": {"status": "INSERT"}}),
    ])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert result.ok and result.status == "INSERT"
    assert transport.token_fetches == 2   # 初次 + 401 后重取
    auth_headers = [r.headers["Authorization"] for r in transport.requests
                    if not r.url.path.endswith("/auth/oauth2/token")]
    assert auth_headers == ["Bearer TOK_1", "Bearer TOK_2"]


def test_tenant_unrecognized_msg_triggers_refresh(monkeypatch):
    """HTTP 200 但 msg=「无法识别当前租户」→ 同样触发 token 重取重放（手册 §6.2）。"""
    _configure(monkeypatch, client_id="cid", client_secret="sec")
    transport = _StubTransport([
        (200, {"code": 401, "msg": "无法识别当前租户"}),
        (200, {"code": 0, "data": {"status": "INSERT"}}),
    ])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert result.ok
    assert transport.token_fetches == 2


def test_static_token_401_no_refresh_loop(monkeypatch):
    """直填 token 模式 401：无法重取（没 OAuth2 凭证）→ 不死循环，直接失败。"""
    _configure(monkeypatch, token="STATIC_TOK")
    transport = _StubTransport([(401, {"msg": "无法识别当前租户"})])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert not result.ok and result.attempts == 1
    assert transport.token_fetches == 0


# ---------- 成功 / 幂等 ----------

def test_success_insert(monkeypatch):
    _configure(monkeypatch, token="tok")
    transport = _StubTransport([(200, {"code": 0, "data": {"status": "INSERT", "srcId": "157"}})])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 157}}, client=client))
    _run(client.aclose())
    assert result.ok and result.status == "INSERT" and result.attempts == 1
    req = transport.requests[0]
    assert req.headers["Authorization"] == "Bearer tok"
    assert req.headers["appCode"] == "123"
    assert req.headers["X-Data-Source"] == "jlt"
    assert str(req.url).endswith("/tenantgz/e-api/ods/push/supervision/supervisor_patrol")


def test_duplicate_counts_as_success(monkeypatch):
    _configure(monkeypatch, token="tok")
    transport = _StubTransport([(200, {"code": 0, "data": {"status": "DUPLICATE_INSERT"}})])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert result.ok and result.status == "DUPLICATE_INSERT"


# ---------- 重试 ----------

def test_retry_on_5xx_then_success(monkeypatch):
    _configure(monkeypatch, token="tok")
    transport = _StubTransport([
        (503, {"msg": "busy"}),
        (200, {"code": 0, "data": {"status": "INSERT"}}),
    ])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert result.ok and result.attempts == 2


def test_retry_exhausted(monkeypatch):
    _configure(monkeypatch, token="tok")
    transport = _StubTransport(["network", "network", "network", "network"])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert not result.ok and result.attempts == 4
    assert "网络错误" in result.error


def test_4xx_no_retry(monkeypatch):
    _configure(monkeypatch, token="tok")
    transport = _StubTransport([(403, {"msg": "no"} )])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert not result.ok and result.attempts == 1 and result.http_status == 403


def test_4xx_error_carries_manual_hint(monkeypatch):
    """手册 §6.2 文案透传：错误信息带排查提示（联系运营/数据持有方）。"""
    _configure(monkeypatch, token="tok")
    transport = _StubTransport([
        (200, {"code": 403, "msg": "应用未开通该接口场景角色"}),
    ])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert not result.ok
    assert "联系穗建通运营" in result.error or "运营" in result.error


def test_authorization_letter_expired_hint(monkeypatch):
    """「授权书已过期/已撤回」→ 提示联系数据持有方。"""
    _configure(monkeypatch, token="tok")
    transport = _StubTransport([
        (200, {"code": 403, "msg": "授权书已过期"}),
    ])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert not result.ok
    assert "数据持有方" in result.error


def test_business_reject_no_retry(monkeypatch):
    _configure(monkeypatch, token="tok")
    transport = _StubTransport([(200, {"code": 1001, "msg": "字段非法"})])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_payload("supervision/supervisor_patrol", {"data": {"id": 1}}, client=client))
    _run(client.aclose())
    assert not result.ok and result.attempts == 1
    assert "1001" in result.error


# ---------- 一键推送（映射+发送） ----------

def _sample_record() -> dict:
    return {
        "id": 157, "record_date": "2026-11-19", "inspection_start_time": "09:30",
        "section": "大兴路", "work_content": "安全文明施工情况正常",
        "status": "已提交", "problems": "", "treatment": "",
    }


def test_push_sup001_end_to_end(monkeypatch):
    _configure(monkeypatch, token="tok")
    transport = _StubTransport([(200, {"code": 0, "data": {"status": "INSERT", "srcId": "157"}})])
    client = httpx.AsyncClient(transport=transport)
    result = _run(push_sup001(
        _sample_record(),
        project_code="PRJ20261119001", user_name="csm", photo_urls=["https://x/y.jpg"],
        created_time="2026-11-19 09:31:00", updated_time="2026-11-19 09:31:00",
        client=client,
    ))
    _run(client.aclose())
    assert result.ok
    assert str(transport.requests[0].url).endswith(
        "/tenantgz/e-api/ods/push/supervision/supervisor_patrol")
    body = json.loads(transport.requests[0].content)
    assert body["data"]["projectCode"] == "PRJ20261119001"
    assert body["data"]["userName"] == "csm"
    assert body["data"]["contentType"] == "安全"


def test_push_sup001_missing_required_propagates(monkeypatch):
    _configure(monkeypatch, token="tok")
    rec = _sample_record()
    rec["work_content"] = ""   # sceneDesc 将缺失 → 必填校验应抛
    from app.services.szcj_sup001_mapper import MissingRequiredError
    with pytest.raises(MissingRequiredError):
        _run(push_sup001(
            rec, project_code="PRJ1", user_name="csm", photo_urls=[],
            created_time="2026-11-19 09:31:00", updated_time="2026-11-19 09:31:00",
        ))


# ---------- 项目编码映射 ----------

def test_project_code_mapping(monkeypatch):
    monkeypatch.setattr(settings, "szcj_project_codes", {"1": "PRJ2026A", "15": "PRJ2026B"}, raising=False)
    assert project_code_for(15) == "PRJ2026B"
    assert project_code_for(1) == "PRJ2026A"
    assert project_code_for(999) == ""      # 未映射返回空
    assert project_code_for(None) == ""
