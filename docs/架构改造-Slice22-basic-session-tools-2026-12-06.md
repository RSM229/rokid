# 架构改造 Slice 22：基础/session 工具拆出（2026-12-06）

## 1. 搬迁内容

### `agent_tools_basic.py`

- `_ask_user`
- `_final`
- `_record_type_catalog`
- `_record_field_template`

依赖：

- `agent_request_plan`
- `record_field_spec`
- `agent_tool_base`
- `agent_tools_read._norm_record_type`

### `agent_tools_session.py`

- `_session_search`
- `_session_get`

依赖：

- `agent_session_events`
- `agent_tool_base`
- `json`

agent_tools 保留 handler alias，registry 引用不变。

## 2. 规模

```
agent_tools.py 5241 → 5135 行
agent_tools_basic.py 新增 83 行
agent_tools_session.py 新增 50 行
```

累计：

```
5912 → 5135 行，约 -777 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_runtime_schema_trim.py
tests/test_agent_session_events.py
tests/test_record_field_spec.py
15 passed
health 200
```

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 5. 风险

- basic 模块依赖 read 模块的 `_norm_record_type`，方向 read→basic 不存在，无环；
- registry 仍留在大文件；
- proposals/write 工具未动。

## 6. 下一步

1. 拆 proposals 外围；
2. 评估 session 工具是否应归 conversation 模块；
3. 最后处理 `_create_work_record` 巨型函数。
