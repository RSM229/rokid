# W5 第一刀：runtime prompt/schema 拆分（2026-12-07）

## 1. 目标

把 `agent_runtime_v2` 的纯 prompt/schema 逻辑拆出，保留 v2 入口与旧测试访问。

## 2. 改动

新模块 `app/services/agent_runtime_prompt.py`：

- `READ_CONCURRENCY`
- `PROPOSAL_TOOLS`
- `V2_TOOLS`
- `_SYSTEM_TEMPLATE`
- `_system_prompt`
- `_tool_schema`
- `_EXTRA_SCHEMAS`
- `_fallback_schema`
- `_ATTACHMENT_TOOL_NAMES`
- `_available_schemas`

v2 保留 import alias（含 `_ATTACHMENT_TOOL_NAMES/_EXTRA_SCHEMAS/_SYSTEM_TEMPLATE`），
测试/旧代码访问不变。

## 3. 规模

```
agent_runtime_v2.py 1599 → 1465（-134）
funcs 29 → 25
```

## 4. 过程中发现并修正的问题

第一次搬 `V2_TOOLS` 时，`READ_CONCURRENCY/PROPOSAL_TOOLS` 没有一起搬，
导致 `V2_TOOLS` 在 import 时引用未定义名字，runtime 测试 collection 报
`NameError: READ_CONCURRENCY`。

已把这两个集合也搬到 prompt 模块，并调整顺序：

```
READ_CONCURRENCY / PROPOSAL_TOOLS -> V2_TOOLS -> template/functions
```

这是 move-only 顺序修正，不改变集合内容。

## 5. 测试修正

两个测试与当前契约不一致：

1. `test_agent_runtime_v2.test_tool_visibility_is_permission_only`
   原断言“无附件也给 attachment 工具”，与 `schema_trim` 的“无附件隐藏”矛盾。
   已改为：
   - 有附件：attachment 工具存在；
   - 无附件：attachment 工具不存在，但 proposal 仍存在。

2. `test_agent_runtime_stream_endpoint`
   用 SimpleNamespace 伪造请求，缺 `images/mentions/material/prefill/form_values`，
   触发 `agent.py` 的 AttributeError。已补真实模型字段默认值。

两处都是测试修正，不改业务行为。

## 6. 验证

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

## 7. 边界

- 只拆纯 prompt/schema；
- `run()` 仍 700+ 行，未拆阶段；
- execute/stream 仍在 v2；
- registry 仍在 agent_tools。

## 8. 下一刀

W5 继续：

1. 拆 parse/simple/query 纯函数；
2. 拆 proposal helpers；
3. 拆 execute/stream；
4. 最后拆 `run` 阶段，保留 SSE 顺序 golden。
