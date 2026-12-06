# 架构改造 Slice 9：Agent 4 模块环拆成 0（2026-12-06）

## 1. 目标

破 4 模块环：

```
agent_context -> agent_request_plan
agent_fact_model -> agent_context
agent_request_plan -> agent_fact_model
agent_request_plan -> agent_item_plan
agent_item_plan -> agent_request_plan
```

## 2. 改动

### merge_user_facts

`agent_context.py` 的纯函数 `merge_user_facts` 下沉到
`app/services/agent_facts.py`：

- `agent_fact_model` 改为从 `agent_facts` import；
- `agent_context` 保留 re-export（旧 import 不变）；
- 去掉 `agent_fact_model -> agent_context` 边。

### has_turn_judgement

`agent_request_plan.py` 的 `has_turn_judgement` 下沉到
`app/services/agent_turn.py`：

- `agent_request_plan` 从新模块 import；
- `agent_item_plan` 从新模块 import；
- 去掉 `agent_item_plan -> agent_request_plan` 边。

## 3. 依赖门禁

```
service_to_router=0
cycles=5   # 6 → 5
```

4 模块 Agent 环已完全消失。

剩余环：

```
54：app.db + models（基础层）
2：form_renderer/municipal_fillers
2：routers.auth/routers.project
2：knowledge_service/rag_index
2：daily_diary_service/period_report_service
```

## 4. 验证

```
tests/test_agent_item_plan.py
tests/test_agent_request_plan.py
tests/test_agent_fact_model.py
tests/test_agent_explicit_facts.py

39 passed, 1 failed
```

失败：

```
test_every_executable_tool_has_a_controlled_action
```

`git stash` 还原本轮文件后，该测试**同样失败**；属于既有工具 registry/ACTION_BY_TOOL
不一致，不是本轮搬迁引入。

## 5. 风险

- `agent_context` 仍 re-export `merge_user_facts`，旧 import 不变；
- `agent_request_plan` 仍 re-export `has_turn_judgement`，旧调用不变；
- 该既有 registry 测试失败仍待处理。

## 6. 下一步

1. 处理 auth/project 2 环；
2. 处理 knowledge_service/rag_index 2 环；
3. 再进入 tools 文件拆分。
