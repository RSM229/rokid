# W5 第四刀：runtime execute/stream 拆分（2026-12-07）

## 1. 目标

把工具执行/输出校验和流式事件 helper 从 `agent_runtime_v2` 拆出。

## 2. 改动

### agent_runtime_execute

- `_validate_output`
- `_is_concurrency_safe`
- `_execute_tool`
- `_run_read_tool`
- `_execute_calls`
- `_call_signature`
- `_json_fallback`

依赖：agent_tools、V2_TOOLS、proposals、result、parse、async_session、model_gateway。

### agent_runtime_stream

- `_safe_emit`
- `_stream_message`

依赖：model_gateway。

v2 保留 alias，run 逻辑不变。

## 3. 规模

```
agent_runtime_v2.py 1121 → 950（-171）
funcs 14 → 5
```

当前 v2 只剩：

- `run`
- `_step_end`
- `_filter_citations`
- `_from_tool_result`
- `_finish`

## 4. 验证

```
test_agent_runtime_visibility.py
test_agent_runtime_v2.py
test_agent_runtime_schema_trim.py
test_agent_runtime_text_tool_calls.py
test_agent_runtime_stream_endpoint.py

40 passed, 1 skipped
smoke: ROUTES 47
health=200
cycles=0
```

## 5. 边界

- `run()` 仍约 730 行，未拆阶段；
- split 只做 move-only，没有改 SSE 顺序；
- `_json_fallback` 仍在 execute（模型调用），不是纯校验；
- 工具 schema/registry 未动。

## 6. 下一刀

W5 最后阶段：

1. 拆 `run` 的内部阶段（setup/meta/model/tool loop/finish）；
2. 保持 `run` 唯一入口；
3. SSE 事件序列 golden；
4. 不按行号硬切。
