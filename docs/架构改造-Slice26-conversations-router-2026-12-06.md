# 架构改造 Slice 26：conversations 路由拆分（2026-12-06）

## 1. 搬迁内容

从 `routers/agent.py` 拆到 `app/routers/agent_conversations.py`：

- `GET /conversations`
- `GET /conversations/{conversation_id}`
- `DELETE /conversations/{conversation_id}`

新 router 在 `agent.py` 中通过：

```python
router.include_router(agent_conversations_router)
```

注册到原 `/api/agent` 前缀下，路径与响应不变。

`/undo` 暂留 agent.py（依赖 `AgentUndoRequest`，下一刀再处理）。

## 2. 规模

```
routers/agent.py 5507 → 5463 行
agent_conversations.py 新增 59 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_chat_progress_api.py
tests/test_agent_conversation_history.py
11 passed
health 200
```

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 5. 风险

- subrouter include 顺序不影响路径；
- `/undo` 仍在 agent.py；
- arch_metrics 当前只统计 agent.py 的 decorator，endpoint 计数会暂时少 3，
  下一轮更新 metrics 脚本；
- 旧 import `app.routers.agent` 仍可用（router 汇总）。

## 6. 下一步

1. 更新 arch_metrics 统计子路由；
2. 拆 requests/progress/executions；
3. 再拆 review-plans/preferences。 
