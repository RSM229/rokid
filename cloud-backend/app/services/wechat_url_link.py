"""微信 URL Link 客户端（小程序直达链接）。

用途：穗建通待办中心 jumpConfig.mobileUrl 需要一个可被外部浏览器/WebView
打开的 https URL。微信小程序页面无法被外部 URL 直达，官方通道是
`wxa/generate_urllink` 产出的 URL Link（https://wxaurl.cn/xxx），点开拉起
小程序并落到指定页面。

凭证：与登录/订阅消息同一套 WECHAT_APP_ID/SECRET（access_token 复用
wechat_notice 的内存缓存，勿重复获取——微信侧 access_token 每日获取有配额）。

限额注意（微信官方口径）：
  - 有效期最长 30 天（expire_type=0, expire_interval）
  - **未发布小程序正式版前无法生成**（errcode 85096 等）
  - is_expire=true 的 Link 每日生成总量有限额，超限 45009
失败口径：返回空串（调用方 fallback 到模板 URL 或穗建通站内弹窗），绝不抛。
"""
from __future__ import annotations

import logging

import httpx

from app.config import settings
from app.services.wechat_notice import get_access_token

logger = logging.getLogger(__name__)


async def generate_url_link(path: str, query: str = "") -> str:
    """生成小程序 URL Link。失败/未配置返回空串（调用方自行兜底）。

    Args:
        path: 小程序页面路径（不带前导 /，如 "pages/todo/index"）
        query: 页面参数（如 "id=101"）
    """
    access_token = await get_access_token()
    if not access_token:
        logger.debug("[url_link] 微信凭证未配置，跳过 URL Link 生成")
        return ""

    url = f"{settings.wechat_api_base}/wxa/generate_urllink?access_token={access_token}"
    payload = {
        "path": path,
        "query": query,
        "is_expire": True,
        "expire_type": 0,
        "expire_interval": 30,   # 30 天：覆盖任务最长周期，过期由派单动作重建
        "env_version": "release",
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json()
    except httpx.HTTPError as exc:
        logger.warning("[url_link] 请求失败（返回空，走兜底）：%s", exc)
        return ""
    except ValueError:
        logger.warning("[url_link] 响应非 JSON")
        return ""

    if body.get("errcode") != 0:
        # 85096: 小程序未发布；43101: 无该接口权限等 —— 常见联调期错误，只记日志
        logger.warning(
            "[url_link] 微信拒绝（errcode=%s）：%s",
            body.get("errcode"), body.get("errmsg"),
        )
        return ""
    link = str(body.get("url_link") or "")
    return link
