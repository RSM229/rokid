# 架构改造 Slice 29：review 列表/详情路由拆分（2026-12-06）

## 1. 搬迁内容

从 `agent.py` 搬到 `app/routers/agent_review_routes.py`：

- `_permission_issues`
- `_review_plan_payload`
- `GET /review-plans`
- `GET /review-plans/{plan_id}`

agent.py：

- 保留 `_permission_issues/_review_plan_payload` re-export（create/update/confirm/execute 仍用）；
- subrouter 注册，路径不变。

## 2. 规模

```
routers/agent.py 4916 → 4840 行
agent_review_routes.py 新增 100 行
```

累计 router：

```
5507 → 4840 行，约 -667 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_review_plan_api.py
3 passed
health 200
```

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
agent_endpoints=42（5 个 router 文件）
```

## 5. 风险

- create/update/confirm/execute 仍在 agent.py；
- `_review_plan_payload` 通过 agent.py re-export 保持旧调用；
- 路径不变。

## 6. 下一步

1. 把 review create/update/confirm/execute 也搬 review 模块；
2. runtime/chat 是最后的大块；
3. runtime_v2 / 前端尚未拆。
