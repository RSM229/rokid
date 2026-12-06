# W5 第二刀：runtime parse/simple/query 拆分（2026-12-07）

## 1. 目标

把 runtime 的消息解析/轻量意图判定/附件文本 helper 从 `agent_runtime_v2` 拆出。

## 2. 改动

新模块 `app/services/agent_runtime_parse.py`：

- `_SIMPLE_CHAT_RE`
- `_SIMPLE_SYSTEM_PROMPT`
- `_SIMPLE_REPLIES`
- `_QUERY_KEYWORDS`
- `_WRITE_KEYWORDS`
- `_simple_reply`
- `_is_simple_chat`
- `_is_query_only`
- `_attachment_block`
- `_parse_args`
- `_parse_text_tool_calls`

v2 保留 import alias，旧测试/调用不变。

## 3. 规模

```
agent_runtime_v2.py 1465 → 1347（-118）
funcs 25 → 19
```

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

- `_attachment_block` 虽含 DB 读取，但仍是独立输入 helper；
- `run()` 仍在 v2，约 730 行；
- execute/stream/proposals 仍在 v2；
- 没有改 SSE 顺序/工具 schema。

## 6. 下一刀

W5 继续：

1. 拆 proposals（`_proposal_work_records/_proposal_hazard/_view_image`）；
2. 拆 execute/validate/stream；
3. 最后拆 `run` 阶段，保留 SSE golden。
