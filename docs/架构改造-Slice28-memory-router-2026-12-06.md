# 架构改造 Slice 28：memory 路由拆分（2026-12-06）

## 1. 搬迁内容

从 `agent.py` 整体搬到 `app/routers/agent_memory_routes.py`：

- 7 个请求类（Preference/ProjectMemory）
- `_preference_payload`
- `_project_memory_payloads`
- `_project_memory_scope`
- `_source_for_project_memory`
- `_project_memory_payload_one`
- 14 个 preferences/project-memories endpoint

agent.py 保留：

- subrouter 注册；
- 旧函数/类 re-export。

路径与响应不变。

## 2. 规模

```
routers/agent.py 5329 → 4916 行
agent_memory_routes.py 新增 440 行
```

累计 router：

```
5507 → 4916 行，约 -591 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_preferences.py
tests/test_agent_project_memory.py
13 passed
health 200
```

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
agent_endpoints=42（4 个 router 文件）
```

## 5. 风险

- 旧 endpoint/class import 通过 agent.py re-export 保持；
- 14 个 endpoint 路径不变；
- 剩余 endpoint：runtime/chat/review-plans/drafts 等。

## 6. 下一步

1. 拆 review-plans/import-plan；
2. 最后拆 runtime/chat 大端点；
3. runtime_v2 1599 行仍未拆。
