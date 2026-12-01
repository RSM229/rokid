"""微信 URL Link 客户端测试（mock httpx，不真实外呼）。"""
from __future__ import annotations

import unittest
from unittest.mock import patch

import httpx

from app.config import settings
from app.services import wechat_url_link as ul


def _wx_response(body: dict) -> httpx.Response:
    request = httpx.Request("POST", "https://api.weixin.qq.com/wxa/generate_urllink")
    return httpx.Response(200, json=body, request=request)


async def _run(coro):
    return await coro


class UrlLinkTests(unittest.IsolatedAsyncioTestCase):
    async def test_success_returns_link(self):
        with patch.object(settings, "wechat_app_id", "wx123"), \
             patch.object(settings, "wechat_app_secret", "secret"), \
             patch.object(ul, "get_access_token", return_value="AT"), \
             patch.object(httpx.AsyncClient, "post",
                          return_value=_wx_response({"errcode": 0, "url_link": "https://wxaurl.cn/ok"})):
            link = await ul.generate_url_link("pages/todo/index", "id=1")
        self.assertEqual(link, "https://wxaurl.cn/ok")

    async def test_wx_error_returns_empty(self):
        """errcode!=0（如 85096 小程序未发布）→ 空串 + warning，不抛。"""
        with patch.object(settings, "wechat_app_id", "wx123"), \
             patch.object(settings, "wechat_app_secret", "secret"), \
             patch.object(ul, "get_access_token", return_value="AT"), \
             patch.object(httpx.AsyncClient, "post",
                          return_value=_wx_response({"errcode": 85096, "errmsg": "miniprogram not released"})):
            link = await ul.generate_url_link("pages/todo/index", "id=1")
        self.assertEqual(link, "")

    async def test_no_access_token_returns_empty(self):
        """微信凭证未配置 → 空串（不外呼）。"""
        with patch.object(ul, "get_access_token", return_value=""):
            link = await ul.generate_url_link("pages/todo/index", "id=1")
        self.assertEqual(link, "")

    async def test_network_error_returns_empty(self):
        """网络失败 → 空串（调用方走兜底），不抛。"""
        async def _boom(*a, **kw):
            raise httpx.ConnectError("no route")

        with patch.object(settings, "wechat_app_id", "wx123"), \
             patch.object(settings, "wechat_app_secret", "secret"), \
             patch.object(ul, "get_access_token", return_value="AT"), \
             patch.object(httpx.AsyncClient, "post", side_effect=_boom):
            link = await ul.generate_url_link("pages/todo/index", "id=1")
        self.assertEqual(link, "")


if __name__ == "__main__":
    unittest.main()
