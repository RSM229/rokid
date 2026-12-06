# 架构改造 Slice 8：acceptance_type 下沉，破 Agent 4 模块环（2026-12-06）

## 1. 目标

破 4 模块 service 环：

```
agent_tools -> form_doc_service -> agent_form_requirements -> agent_tools
```

实际环边：

- `agent_tools -> agent_form_requirements`
- `form_doc_service -> agent_form_requirements`
- `agent_form_requirements -> agent_tools` ← 要消掉的回边

## 2. 改动

`agent_form_requirements` 只反向依赖 agent_tools 的一个纯函数：

```python
from app.services.agent_tools import _infer_acceptance_type
```

把 `_ACCEPTANCE_INFER` + `_infer_acceptance_type` 下沉到
`app/services/acceptance_type.py`：

- `infer_acceptance_type`
- `_ACCEPTANCE_INFER`

两边改为：

- `agent_tools`：import `infer_acceptance_type as _infer_acceptance_type`
- `agent_form_requirements`：import 同一函数

不再有 `agent_form_requirements -> agent_tools`。

## 3. 验证

```
tests/test_agent_acceptance_contract.py
tests/test_agent_field_view.py
tests/test_agent_form_repair.py

44 passed, 4 failed
```

4 个失败均为容器内缺少前端文件：

```
/wechat-miniprogram/miniprogram/pages/work/index.wxml
```

属于测试环境路径问题，不在 acceptance 逻辑。

## 4. 依赖门禁

```
service_to_router=0
cycles=6   # 7 → 6
agent_tools lines=5878 funcs=163
```

已破掉：

```
agent_form_requirements -> agent_tools
```

4 模块 Agent 环消失。

## 5. 剩余环

```
54：app.db + models（基础层）
4：agent_context/agent_fact_model/agent_item_plan/agent_request_plan
2：form_renderer/municipal_fillers
2：routers.auth/routers.project
2：knowledge_service/rag_index
2：daily_diary_service/period_report_service
```

## 6. 风险

- 验收类型推断只有一份实现，行为不变；
- 4 个前端路径失败是环境问题，不归因本刀；
- 54 模块基础层环仍未处理。

## 7. 下一步

1. 破 context/request_plan/fact_model/item_plan 4 模块环；
2. 处理 auth/project 环；
3. 进入 tools 文件拆分。
