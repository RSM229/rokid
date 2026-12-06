# 架构改造 Slice 21：附件工具拆出（2026-12-06）

## 1. 搬迁内容

从 `agent_tools.py` 搬到 `app/services/agent_tools_attachments.py`：

- `_attachment_row`（内部 helper）
- `_attachment_describe`
- `_attachment_read_text`
- `_attachment_read_table`
- `_attachment_view_image`
- `_attachment_search`

新模块只依赖：

- `agent_tool_base.ToolContext/_ok`
- `agent_attachment_service`
- `json`

agent_tools 保留 handler alias，registry 引用不变。

## 2. 规模

```
agent_tools.py 5369 → 5241 行
agent_tools_attachments.py 新增 143 行
```

累计：

```
agent_tools.py 5912 → 5241 行，约 -671 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_attachment_handle.py
tests/test_agent_attachment_service.py
tests/test_agent_runtime_schema_trim.py
13 passed
health 200
```

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 5. 风险

- 附件 handler 内部逻辑逐行搬运；
- registry 仍留在大文件；
- 容器测试目录旧快照缺两份测试，已临时同步。

## 6. 下一步

1. session_search/session_get；
2. ask_user/final/record_type_catalog/record_field_template；
3. proposals/write 工具（风险最高，最后做）。
