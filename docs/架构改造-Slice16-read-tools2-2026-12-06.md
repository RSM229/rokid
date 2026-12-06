# 架构改造 Slice 16：第二批只读工具拆出（2026-12-06）

## 1. 搬迁内容

新增到 `app/services/agent_tools_read.py`：

- `_knowledge_search`
- `_knowledge_read`
- `_kb_template_get`
- `_kb_rule_eval`
- `_kb_validate_draft`

同时把 `_need_more` 从 `agent_tools.py` 下沉到 `agent_tool_base.py`
（只依赖 `agent_reply_variants`），read 模块不再反向 import agent_tools。

## 2. 规模

```
agent_tools.py 5753 → 5625 行
agent_tools_read.py 102 → 229 行
```

agent_tools 保留 handler alias，registry 引用不变。

## 3. 验证

```
import smoke: ROUTES 47
tests/test_tool_output.py
tests/test_agent_runtime_schema_trim.py
tests/test_knowledge_runtime_tools.py
28 passed
health 200
```

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 5. 风险

- `agent_tool_base` 现在依赖 `agent_reply_variants`（纯函数模块，无回边）；
- read 模块仍依赖 `knowledge_compiler.runtime` / `kb_search` / `rag_index`；
- registry 仍在大文件。

## 6. 下一步

继续搬剩余只读工具：

- `_kb_record_resolve` / `_kb_process_path` / `_kb_knowledge_query`
- `_kb_case_match` / `_kb_text_search` / `_kb_read_source`
- `_kb_table_query` / `_kb_approval_get` / `_kb_approval_decide`
- `_read_spill` / `_query_regulation`

这些依赖更杂，先源码级确认是否有共享 helper 需要一起搬。
