# 架构改造 Slice 19：regulation 查询下沉，只读工具搬完（2026-12-06）

## 1. 改动

### cite

`_cite` 从 agent_tools 下沉到 `agent_tool_base.cite`，agent_tools/read 共用。

### regulation

搬到 `app/services/agent_tools_read.py`：

- `_FORM_LIKE_HINTS`
- `is_form_like_doc`
- `_query_regulation`

read 模块新增 logger，agent_tools 保留 handler alias。

## 2. 规模

```
agent_tools.py 5513 → 5416 行
agent_tools_read.py 351 → 454 行
agent_tool_base.py 增加 cite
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

## 5. 当前 tools 拆分进度

已从 agent_tools 搬出：

- 3 个 query 工具
- 5 个 knowledge/rule 工具
- 5 个 kb read/table/approval 工具
- `_read_spill`
- `_query_regulation`

agent_tools 从 5912 → 5416 行（约 -496 行）。

## 6. 风险

- registry 仍在大文件；
- 写/提案工具（`_create_work_record` 约 800 行）仍未搬；
- `_cite` 下沉后 agent_tools 仍用 alias，无行为变化。

## 7. 下一步

1. 抽 registry 到 `agent_tool_registry.py`；
2. 再拆 proposals/write 工具；
3. 不碰 800 行 `_create_work_record`，先拆外围。
