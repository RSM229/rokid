"""穗建通 SSO 客户端签名与票据兑换测试（不真实外呼，mock httpx）。"""
from __future__ import annotations

import hashlib
import secrets
import time
from unittest.mock import patch

import httpx
import pytest

from app.config import settings
from app.services.szjt_sso_client import (
    SzjtExchangeError,
    SzjtNotConfiguredError,
    SzjtUser,
    build_signed_headers,
    derive_user_code,
    exchange_ticket,
)


# ---------- 签名 ----------

def test_signed_headers_checksum_matches_spec():
    """CheckSum 必须等于 SHA1(AppSecret+Nonce+CurTime) 小写十六进制（文档 §4.1）。"""
    with patch.object(settings, "szjt_app_key", "TEST_APP"), \
         patch.object(settings, "szjt_app_secret", "test-secret-123"):
        headers = build_signed_headers()
        expected = hashlib.sha1(
            ("test-secret-123" + headers["Nonce"] + headers["CurTime"]).encode("utf-8")
        ).hexdigest()
        assert headers["CheckSum"] == expected
        assert headers["CheckSum"] == headers["CheckSum"].lower()
        assert headers["AppKey"] == "TEST_APP"
        assert len(headers["Nonce"]) <= 36  # 文档约束：≤36 字符
        assert headers["CurTime"] == str(int(time.time()))  # 秒级字符串


def test_nonce_unique_per_call():
    """Nonce 每次请求必须唯一（防重放，文档安全实践 §十.3）。"""
    with patch.object(settings, "szjt_app_key", "A"), \
         patch.object(settings, "szjt_app_secret", "S"):
        nonces = {build_signed_headers()["Nonce"] for _ in range(50)}
        assert len(nonces) == 50


def test_missing_credentials_raises_not_configured():
    """凭证缺失 → 明确异常（不静默 mock —— 生产铁律）。"""
    with patch.object(settings, "szjt_app_key", ""), \
         patch.object(settings, "szjt_app_secret", ""):
        with pytest.raises(SzjtNotConfiguredError, match="SZJT_APP_KEY"):
            build_signed_headers()


# ---------- userCode 派生（v2.0 assigneeCode 口径） ----------

def test_derive_user_code_prefers_stored():
    assert derive_user_code("UC123", "456") == "UC123"


def test_derive_user_code_falls_back_to_uc_plus_userid():
    """文档规律：userId=1461… → assigneeCode=UC1461…（UC+userId）。"""
    assert derive_user_code("", "1461613321869462235") == "UC1461613321869462235"
    assert derive_user_code(None, "123") == "UC123"


def test_derive_user_code_rejects_when_no_identity():
    with pytest.raises(SzjtExchangeError, match="userCode"):
        derive_user_code("", "")


# ---------- 票据兑换（mock HTTP） ----------

def _mock_response(json_body: dict, status_code: int = 200) -> httpx.Response:
    request = httpx.Request("POST", "https://todo.example.com/api/open/todo/exchange")
    return httpx.Response(status_code, json=json_body, request=request)


def test_exchange_ticket_success():
    body = {
        "code": 0,
        "data": {
            "todoId": 10234,
            "userId": 1461613321869462235,
            "userName": "李四",
            "phone": "13800138000",
            "businessType": "GDJL_TASK",
            "businessId": 20260705001,
        },
    }
    fake_client = httpx.AsyncClient()
    with patch.object(settings, "szjt_app_key", "A"), \
         patch.object(settings, "szjt_app_secret", "S"), \
         patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
         patch.object(httpx.AsyncClient, "post", return_value=_mock_response(body)):
        import asyncio
        user = asyncio.run(exchange_ticket("valid-ticket"))
    assert isinstance(user, SzjtUser)
    assert user.phone == "13800138000"
    assert user.user_name == "李四"
    assert user.todo_id == 10234
    assert user.business_type == "GDJL_TASK"


def test_exchange_ticket_expired_maps_to_error():
    """兑换失败 = HTTP 200 + code=403（票据不存在/已使用/已过期）——文档 §5.7。"""
    body = {"code": 403, "msg": "票据已过期"}
    with patch.object(settings, "szjt_app_key", "A"), \
         patch.object(settings, "szjt_app_secret", "S"), \
         patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
         patch.object(httpx.AsyncClient, "post", return_value=_mock_response(body)):
        import asyncio
        with pytest.raises(SzjtExchangeError, match="票据"):
            asyncio.run(exchange_ticket("expired"))


def test_signature_error_surfaced():
    """OPENAPI_SIGNATURE_ERROR → 原始码透传（排查签名问题不打折）。"""
    body = {"code": 401, "msg": "签名校验失败", "data": "OPENAPI_SIGNATURE_ERROR"}
    with patch.object(settings, "szjt_app_key", "A"), \
         patch.object(settings, "szjt_app_secret", "S"), \
         patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
         patch.object(httpx.AsyncClient, "post", return_value=_mock_response(body)):
        import asyncio
        with pytest.raises(SzjtExchangeError, match="OPENAPI_SIGNATURE_ERROR"):
            asyncio.run(exchange_ticket("x"))


def test_empty_user_identity_rejected():
    """兑换成功但无 phone/userId → 拒绝（防半身份建号）。"""
    body = {"code": 0, "data": {"todoId": 1}}
    with patch.object(settings, "szjt_app_key", "A"), \
         patch.object(settings, "szjt_app_secret", "S"), \
         patch.object(settings, "szjt_todo_base_url", "https://todo.example.com"), \
         patch.object(httpx.AsyncClient, "post", return_value=_mock_response(body)):
        import asyncio
        with pytest.raises(SzjtExchangeError, match="身份为空"):
            asyncio.run(exchange_ticket("x"))
