# 架构改造 Slice 25：conversation store 下沉（2026-12-06）

## 1. 搬迁内容

从 `agent_tools.py` 整体搬到 `app/services/agent_conversation_store.py`：

- `_project_condition`
- `record_conversation_message`
- `record_conversation_projection`
- `_write_projection`
- `append_conversation_response`
- `_conversation_content`
- summary cache helpers（client/scope/get/set/invalidate）
- `list_conversation_summaries`
- `get_conversation_detail`
- `delete_conversation`
- `_projection_locks`

agent_tools 保留 import alias，router/旧调用不变。

## 2. 规模

```
agent_tools.py 4968 → 4435 行
agent_conversation_store.py 新增 567 行
```

累计：

```
5912 → 4435 行，约 -1477 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_conversation_history.py
tests/test_agent_runtime_schema_trim.py
15 passed
health 200
```

覆盖分页、has_more、项目隔离、legacy memory、schema 裁剪。

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 5. 风险

- store 仍依赖 agent_session_events / agent_context；
- 消息投影锁随之下沉；
- 会话缓存 helper 与 store 同模块，后续可再拆 cache；
- router import alias 不变。

## 6. 下一步

1. 抽 `_create_work_record` 外围（先不碰核心 800 行）；
2. 或先拆 routers/agent；
3. registry TOOLS/dispatch 仍需 handler 拆完后再搬。
