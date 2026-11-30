"""穗建通 SSO 路由测试：三条登录路径 + 自动建号 + 命中链（内存 SQLite）。

沿用项目现有 unittest.IsolatedAsyncioTestCase 风格（无 pytest-asyncio 依赖，
与 test_miniprogram_registration_policy.py 同构）。
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from httpx import AsyncClient, ASGITransport
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.models.user import (
    AUDIT_APPROVED,
    ORG_ROLE_SUPER_ADMIN,
    User,
    UserRole,
)
from app.routers.auth import hash_password
from app.routers import szjt_sso
from app.services.szjt_sso_client import SzjtUser, SzjtExchangeError


def _szjt_user(**kw) -> SzjtUser:
    defaults = dict(
        user_code="UC1461613321869462235",
        user_id="1461613321869462235",
        user_name="李四",
        phone="13800138000",
    )
    defaults.update(kw)
    return SzjtUser(**defaults)


class SzjtSsoRouterTests(unittest.IsolatedAsyncioTestCase):
    """每条用例独立内存库，互不污染（建号/命中链对库状态敏感）。"""


    async def asyncSetUp(self):
        import app.db as db_mod

        self.engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}
        )
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async def _override():
            async with self.factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override
        self.api = AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        )

    async def asyncTearDown(self):
        await self.api.aclose()
        app.dependency_overrides.clear()
        await self.engine.dispose()

    # ---------- 路径 A：ticket 兑换 ----------

    async def test_ticket_exchange_auto_provisions_new_user(self):
        mock_szjt = _szjt_user(todo_id=10234, business_type="GDJL_TASK", business_id=1)
        with patch.object(settings, "szjt_app_key", "K"), \
             patch.object(settings, "szjt_app_secret", "S"), \
             patch.object(szjt_sso, "exchange_ticket", return_value=mock_szjt), \
             patch.object(szjt_sso, "batch_sync_users", return_value={"code": 3001}):
            resp = await self.api.post("/api/szjt/sso/exchange", json={"ticket": "t123"})

        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        # _token_response 完整形态（与微信登录同构 → 前端拦截器零改动）
        self.assertTrue(body["bound"])
        self.assertTrue(body["access_token"])
        self.assertTrue(body["username"].startswith("szjt_"))
        self.assertEqual(body["login_source"], "szjt_todo")
        self.assertEqual(body["szjt_todo"]["todo_id"], 10234)

        async with self.factory() as db:
            user = (await db.execute(
                select(User).where(User.username == body["username"])
            )).scalar_one()
            self.assertIsNone(user.org_role)          # SSO 建号绝不给公司级角色
            self.assertIsNone(user.project_id)        # 项目岗位由加入项目授予
            self.assertEqual(user.audit_status, AUDIT_APPROVED)
            self.assertEqual(user.platform_user_id, "1461613321869462235")
            self.assertEqual(user.szjt_user_code, "UC1461613321869462235")
            self.assertEqual(user.phone, "13800138000")

    async def test_ticket_exchange_matches_existing_phone(self):
        """命中链第 3 级：phone 匹配既有账号（最常见存量场景）。"""
        async with self.factory() as db:
            existing = User(
                username="site_chief",
                password_hash=hash_password("x" * 12),
                real_name="王总监",
                role=UserRole.INSPECTOR.value,
                phone="13800138000",
                audit_status=AUDIT_APPROVED,
            )
            db.add(existing)
            await db.commit()
            existing_id = existing.id

        with patch.object(settings, "szjt_app_key", "K"), \
             patch.object(settings, "szjt_app_secret", "S"), \
             patch.object(szjt_sso, "exchange_ticket", return_value=_szjt_user()), \
             patch.object(szjt_sso, "batch_sync_users", return_value={"code": 3001}):
            resp = await self.api.post("/api/szjt/sso/exchange", json={"ticket": "t"})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["username"], "site_chief")
        self.assertEqual(body["user_id"], existing_id)
        # 命中即回填穗建通标识（不重复建号）
        async with self.factory() as db:
            user = await db.get(User, existing_id)
            self.assertEqual(user.platform_user_id, "1461613321869462235")

    async def test_auto_provision_disabled_rejects(self):
        """开关关闭：本地无账号 → 403 引导管理员（绝不静默开号）。"""
        with patch.object(settings, "szjt_app_key", "K"), \
             patch.object(settings, "szjt_app_secret", "S"), \
             patch.object(settings, "szjt_auto_provision", False), \
             patch.object(szjt_sso, "exchange_ticket", return_value=_szjt_user()):
            resp = await self.api.post("/api/szjt/sso/exchange", json={"ticket": "t"})
        self.assertEqual(resp.status_code, 403)
        self.assertIn("管理员", resp.json()["detail"])

    async def test_super_admin_blocked_from_miniprogram_channel(self):
        """超管命中 SSO → 沿用 _token_response 拦截口径（外部身份不是越权旁路）。"""
        async with self.factory() as db:
            db.add(User(
                username="root_admin",
                password_hash=hash_password("x" * 12),
                real_name="超管",
                role=UserRole.INSPECTOR.value,
                phone="13800138000",
                org_role=ORG_ROLE_SUPER_ADMIN,
                audit_status=AUDIT_APPROVED,
            ))
            await db.commit()

        with patch.object(settings, "szjt_app_key", "K"), \
             patch.object(settings, "szjt_app_secret", "S"), \
             patch.object(szjt_sso, "exchange_ticket", return_value=_szjt_user()):
            resp = await self.api.post("/api/szjt/sso/exchange", json={"ticket": "t"})
        self.assertEqual(resp.status_code, 403)
        self.assertIn("超级管理员", resp.json()["detail"])

    # ---------- 路径 C：手机号登录 ----------

    async def test_phone_login_requires_szjt_registered_number(self):
        """穗建通查无此号 → 404（自动建号只信任平台背书的手机号）。"""
        with patch.object(settings, "szjt_app_key", "K"), \
             patch.object(settings, "szjt_app_secret", "S"), \
             patch.object(settings, "szjt_phone_login_enabled", True), \
             patch.object(szjt_sso, "query_user_by_phone", return_value=None):
            resp = await self.api.post(
                "/api/szjt/sso/phone-login", json={"phone": "13900000000"}
            )
        self.assertEqual(resp.status_code, 404)
        self.assertIn("穗建通", resp.json()["detail"])

    async def test_phone_login_success_provisions(self):
        with patch.object(settings, "szjt_app_key", "K"), \
             patch.object(settings, "szjt_app_secret", "S"), \
             patch.object(settings, "szjt_phone_login_enabled", True), \
             patch.object(szjt_sso, "query_user_by_phone", return_value=_szjt_user()), \
             patch.object(szjt_sso, "batch_sync_users", return_value={"code": 3001}):
            resp = await self.api.post(
                "/api/szjt/sso/phone-login", json={"phone": "13800138000"}
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["login_source"], "szjt_phone")

    # ---------- 凭证未配置 → 503 ----------

    async def test_not_configured_returns_503(self):
        """凭证缺失：503 + 指引文案（与 szcj_push 同口径，不静默空跑）。"""
        with patch.object(settings, "szjt_app_key", ""), \
             patch.object(settings, "szjt_app_secret", ""):
            resp = await self.api.post("/api/szjt/sso/exchange", json={"ticket": "t"})
        self.assertEqual(resp.status_code, 503)
        self.assertIn("SZJT_APP_KEY", resp.json()["detail"])

    async def test_expired_ticket_maps_to_401(self):
        """票据过期：401 + 自助指引（回待办中心重点）——不给模糊 500。"""
        with patch.object(settings, "szjt_app_key", "K"), \
             patch.object(settings, "szjt_app_secret", "S"), \
             patch.object(szjt_sso, "exchange_ticket",
                          side_effect=SzjtExchangeError("穗建通业务错误（code=403）：票据已过期")):
            resp = await self.api.post("/api/szjt/sso/exchange", json={"ticket": "t"})
        self.assertEqual(resp.status_code, 401)
        self.assertIn("重新", resp.json()["detail"])

    # ---------- 批量同步失败不阻塞登录 ----------

    async def test_sync_failure_does_not_block_login(self):
        """回写穗建通失败（如框架暂不可达）→ 登录照常（同步可重试）。"""
        with patch.object(settings, "szjt_app_key", "K"), \
             patch.object(settings, "szjt_app_secret", "S"), \
             patch.object(szjt_sso, "exchange_ticket", return_value=_szjt_user()), \
             patch.object(szjt_sso, "batch_sync_users",
                          side_effect=SzjtExchangeError("网络不可达")):
            resp = await self.api.post("/api/szjt/sso/exchange", json={"ticket": "t"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["access_token"])
