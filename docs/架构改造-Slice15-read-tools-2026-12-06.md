# 架构改造 Slice 15：第一批只读工具拆出（2026-12-06）

## 1. 目标

tools 拆分第一刀：把低风险只读查询从 `agent_tools.py` 拆到
`app/services/agent_tools_read.py`。

## 2. 搬迁内容

- `_norm_record_type`
- `_query_work_records`
- `_query_hazards`
- `_query_documents`

新模块从 `agent_tool_base` import `ToolContext` / `_ok`，不再反向 import
agent_tools。

agent_tools 保留 import alias，registry 的 handler 引用不变。

## 3. 规模

```
agent_tools.py 5831 → 5753 行
agent_tools_read.py 新增约 102 行
```

## 4. 验证

```
import smoke: ROUTES 47
tests/test_tool_output.py
tests/test_agent_runtime_schema_trim.py
tests/test_agent_item_plan.py
19 passed
health 200
```

## 5. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

本刀不改变环数量，只拆文件职责。

## 6. 风险

- registry 仍留在大文件；
- 只搬了 3 个 query + 1 个 helper，其余 read tools（knowledge/rule/approval）
  仍在 agent_tools；
- 新模块依赖 agent_request_plan 的 canonical_record_type，无回边。

## 7. 下一步

继续搬只读工具：

- `_knowledge_search` / `_knowledge_read`
- `_kb_template_get` / `_kb_rule_eval` / `_kb_validate_draft`
- `_kb_record_resolve` / `_kb_process_path` / `_kb_knowledge_query`
- `_kb_case_match` / `_kb_text_search` / `_kb_read_source`
- `_kb_table_query` / `_kb_approval_get` / `_kb_approval_decide`
- `_read_spill` / `_query_regulation`

一次继续搬 3–5 个，保持 import smoke + tool schema 测试。
