# W7：public endpoint 白名单修正（2026-12-07）

## 1. 背景

隔离全量里 `test_public_endpoints` 失败：

```
unexpected = [
  GET /api/media/attachment/{attachment_id}/image,
  GET /health/live,
  GET /health/ready,
  GET /metrics,
  POST /api/szjt/sso/exchange,
  POST /api/szjt/sso/exchange-framework,
  POST /api/szjt/sso/phone-login,
]
```

这些接口确实不需要标准 `Depends(get_current_user)`，但各有明确原因：

- health live/ready：探针；
- /metrics：Prometheus 抓取；
- SSO ticket/framework/phone-login：登录前流程；
- media attachment image：手动 access_token/Bearer + 用户/项目归属校验。

## 2. 改动

`tests/test_public_endpoints.py`：

- `PUBLIC_ENDPOINTS` 增加 health/live、health/ready、/metrics、三个 SSO 登录入口；
- `MANUAL_AUTH_ENDPOINTS` 增加 media attachment image；
- 401 巡检把 `{attachment_id}` 替换成 `1`，真实打一次无 token 请求。

没有改业务鉴权代码。

## 3. 验证

```
python -m pytest tests/test_public_endpoints.py -q
5 passed
```

其中 `test_manual_auth_endpoints_reject_anonymous` 对 media attachment 返回 401。

## 4. 边界

- 白名单是“显式豁免”，不是放行；401 巡检仍覆盖；
- /metrics 仍依赖网络层限制；
- SSO 入口依赖 ticket/token/平台校验；
- 没有新增公开接口。

## 5. 下一步

- `test_agent_request_plan` 仍缺 19 个工具 action 映射，是既有宽缺口；
- 前端 WXML 类失败（field view / photo card / pending type）仍未修；
- 隔离全量 26 failed 需继续下降。
