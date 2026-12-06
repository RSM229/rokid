# 架构改造 Slice 17：第三批只读工具拆出（2026-12-06）

## 1. 搬迁内容

新增到 `app/services/agent_tools_read.py`：

- `_kb_record_resolve`
- `_kb_process_path`
- `_kb_knowledge_query`
- `_kb_case_match`
- `_kb_text_search`

agent_tools 保留 handler alias，registry 引用不变。

## 2. 规模

```
agent_tools.py 5625 → 5574 行
agent_tools_read.py 229 → 287 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_runtime_schema_trim.py
tests/test_knowledge_runtime_tools.py
tests/test_tool_output.py
28 passed
health 200
```

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 5. 风险

- 五个工具仍依赖 `knowledge_compiler.runtime`；
- registry 仍在大文件；
- 剩余 read 工具依赖更杂。

## 6. 下一步

剩余只读工具：

- `_kb_read_source` / `_kb_table_query`
- `_kb_approval_get` / `_kb_approval_decide`
- `_read_spill`
- `_query_regulation`

下一刀先看 `_kb_read_source` / `_kb_table_query` 是否依赖 agent_tools 内部 helper，
再决定能否直接搬。
