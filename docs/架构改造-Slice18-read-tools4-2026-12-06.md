# 架构改造 Slice 18：第四批只读工具拆出（2026-12-06）

## 1. 搬迁内容

新增到 `app/services/agent_tools_read.py`：

- `_kb_read_source`
- `_kb_table_query`
- `_kb_approval_get`
- `_kb_approval_decide`
- `_read_spill`

agent_tools 保留 handler alias，registry 引用不变。

## 2. 规模

```
agent_tools.py 5574 → 5517 行
agent_tools_read.py 287 → 351 行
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

## 5. 未搬

`_query_regulation` 仍留在 agent_tools，因为它依赖：

- `_cite`
- `is_form_like_doc`
- `logger`

下一刀先确认这两个 helper 能否一起搬到 read 模块。

## 6. 下一步

1. 下沉 `_cite` / `is_form_like_doc`（若可）；
2. 搬 `_query_regulation`；
3. 开始 registry 拆分或 proposals/write 工具。
