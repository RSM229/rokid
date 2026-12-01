"""穗建通统一应用集成框架 · 公共签名与 SSO 交换。

依据 framework_intro.md：
- 公用 Head 头：Nonce(<=36) / CurTime(UTC秒,字符串) / AppKey / CheckSum
- CheckSum = SHA1(AppSecret + Nonce + CurTime) 十六进制小写
- SSO 三步：
  1) POST {API_URI}/yjy/external/open/get/windows/loginCredentials  验 token 归属本服务窗
  2) GET  {API_URI}/yjy/external/open/get/user/basic/info/by/token   查用户基本信息
  3) 命中本地账号 -> 签发本应用 token；未命中 -> （示例直接建 mock 用户，真实项目可回 403 引导注册）
"""

import hashlib
import os
import secrets
import time
import uuid
from typing import Any, Dict, Optional

import httpx

# ---------- 配置 ----------

API_BASE = os.getenv("SZJT_API_BASE", "http://183.6.48.123:30680").rstrip("/")
APP_KEY = os.getenv("SZJT_APP_KEY", "")
APP_SECRET = os.getenv("SZJT_APP_SECRET", "")
WINDOWS_ID = os.getenv("SZJT_WINDOWS_ID", "")
TOKEN_TTL = int(os.getenv("APP_TOKEN_TTL", "43200"))

# 时间容差：框架侧一般校验 CurTime 与服务器时间偏差（文档未给出具体值，保守 5 分钟）
CLOCK_SKEW_SECONDS = 300


def credentials_configured() -> bool:
    return bool(APP_KEY and APP_SECRET and WINDOWS_ID)


# ---------- 签名 ----------

def build_common_headers() -> Dict[str, str]:
    """构造公用 Head 头（含 CheckSum 签名）。"""
    nonce = uuid.uuid4().hex  # 32 字符，满足 <=36
    cur_time = str(int(time.time()))
    checksum = hashlib.sha1((APP_SECRET + nonce + cur_time).encode("utf-8")).hexdigest()
    return {
        "Content-Type": "application/json",
        "Nonce": nonce,
        "CurTime": cur_time,
        "AppKey": APP_KEY,
        "CheckSum": checksum,
    }


# ---------- 框架 API 调用 ----------

def _normalize(body: dict) -> Dict[str, Any]:
    """框架返回码：文档示例 code=3001 为操作成功。"""
    return {"raw_code": body.get("code"), "msg": body.get("msg", ""), "data": body.get("data") or {}}


def verify_login_credentials(framework_token: str) -> Dict[str, Any]:
    """第一步：验登录凭证，返回手机号（默认凭证）。"""
    headers = build_common_headers()
    headers["Authorization"] = framework_token
    resp = httpx.post(
        f"{API_BASE}/yjy/external/open/get/windows/loginCredentials",
        headers=headers,
        json={"windowsId": WINDOWS_ID},
        timeout=10.0,
    )
    resp.raise_for_status()
    out = _normalize(resp.json())
    out["login_credentials"] = out["data"].get("loginCredentials", "")
    return out


def get_user_by_token(framework_token: str) -> Dict[str, Any]:
    """第二步：按 token 查框架用户基本信息（userId/phone/userName/account/avatar）。"""
    headers = build_common_headers()
    headers["Authorization"] = framework_token
    resp = httpx.get(
        f"{API_BASE}/yjy/external/open/get/user/basic/info/by/token",
        headers=headers,
        timeout=10.0,
    )
    resp.raise_for_status()
    out = _normalize(resp.json())
    user = out["data"] if isinstance(out["data"], dict) else {}
    out["user"] = {
        "userId": user.get("userId", ""),
        "phone": user.get("phone", ""),
        "userName": user.get("userName", ""),
        "account": user.get("account", ""),
        "avatar": user.get("avatar", ""),
    }
    # authInfos 可能含身份证号等敏感字段，仅用于内部实名判定，绝不透传给前端
    return out


def batch_sync_users(users: list) -> Dict[str, Any]:
    """3.2.2 用户批量同步（绑定用户与服务窗关系）。建号后调用。"""
    headers = build_common_headers()
    headers["windowsId"] = WINDOWS_ID
    resp = httpx.post(
        f"{API_BASE}/yjy/external/open/user/batch/add",
        headers=headers,
        json={"batchId": uuid.uuid4().hex, "user": users},
        timeout=10.0,
    )
    resp.raise_for_status()
    return _normalize(resp.json())


# ---------- 本地会话（示例级：内存 + 简单签名，生产请换 JWT + 存储） ----------

_sessions: Dict[str, float] = {}  # app_token -> expire_ts


def issue_app_token(user_id: str) -> str:
    token = "app_" + secrets.token_hex(16)
    _sessions[token] = time.time() + TOKEN_TTL
    return token


def check_app_token(token: str) -> bool:
    exp = _sessions.get(token)
    if exp is None:
        return False
    if time.time() > exp:
        _sessions.pop(token, None)
        return False
    return True


MOCK_USER = {
    "userId": "mock-user-001",
    "phone": "13800000001",
    "userName": "张监理",
    "account": "13800000001",
    "avatar": "",
}


def sso_exchange(framework_token: str) -> Dict[str, Any]:
    """SSO 主流程：凭证齐备走真实框架 API，否则返回 mock 用户（联调用）。"""
    if not credentials_configured():
        return {
            "mock": True,
            "reason": "AppKey/AppSecret/windowsId 未配置（backend/.env），返回 mock 用户",
            "user": dict(MOCK_USER, source="mock"),
        }

    try:
        step1 = verify_login_credentials(framework_token)
        if step1["raw_code"] != 3001:
            return {"mock": False, "error": f"验凭证失败: code={step1['raw_code']} msg={step1['msg']}"}

        step2 = get_user_by_token(framework_token)
        if step2["raw_code"] != 3001:
            return {"mock": False, "error": f"查用户失败: code={step2['raw_code']} msg={step2['msg']}"}

        user = step2["user"]
        if not user["phone"]:
            # 回退用第一步拿到的凭证（默认=手机号）
            user["phone"] = step1.get("login_credentials", "")
        user["source"] = "szjt"
        return {"mock": False, "user": user}
    except httpx.HTTPError as exc:
        return {"mock": False, "error": f"框架 API 请求异常: {exc}"}
