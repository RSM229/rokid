# 架构改造 Slice 27：requests/progress 路由拆分（2026-12-06）

## 1. 搬迁内容

从 `agent.py` 拆到 `app/routers/agent_requests.py`：

- `GET /requests`
- `GET /requests/{request_id}`
- `POST /requests/{request_id}/progress`
- `POST /requests/{request_id}/progress/batch`
- `GET /executions/{execution_id}`

同时把两个 Pydantic 类搬过去：

- `AgentProgressEventRequest`
- `AgentProgressBatchRequest`

agent.py 通过 subrouter 注册，路径不变。

## 2. import facade

测试直接调用：

```python
agent.get_agent_request(...)
```

所以 agent.py 保留被移动函数的 re-export，不重复注册路由。

## 3. 规模

```
routers/agent.py 5463 → 5315 行
agent_requests.py 新增 172 行
```

## 4. 验证

```
import smoke: ROUTES 47
tests/test_agent_chat_progress_api.py
3 passed
health 200
```

## 5. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
agent_endpoints=42（metrics 已统计 agent.py + 两个 subrouter）
```

## 6. 风险

- 子路由 include 已通过 API 测试；
- Pydantic 类搬出后，agent.py 仍 re-export，旧 import 不变；
- 其余 endpoint 仍在 agent.py。

## 7. 下一步

1. 拆 review-plans/import-plan；
2. 拆 preferences/project-memories；
3. 最后处理 runtime/chat 大端点。
