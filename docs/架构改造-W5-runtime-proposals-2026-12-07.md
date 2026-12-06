# W5 第三刀：runtime proposals/result 拆分（2026-12-07）

## 1. 目标

把 runtime 的 proposal 工具和结果构造从 `agent_runtime_v2` 拆出。

## 2. 改动

### agent_runtime_result

- `_ok`
- `_error`

v2/proposals 共用，避免 proposals 反向 import v2。

### agent_runtime_proposals

- `_proposal_work_records`
- `_proposal_hazard`
- `_view_image`

依赖：agent_tools、agent_review_plan、models、agent_attachment_service、select/json/re。

v2 保留 alias：

```python
from ...proposals import _proposal_hazard, _proposal_work_records, _view_image
from ...result import _error, _ok
```

## 3. 规模

```
agent_runtime_v2.py 1347 → 1121（-226）
funcs 19 → 14
```

## 4. 过程中发现并修正的问题

结果模块函数名是 `_ok/_error`，第一次 import 写成：

```python
from ...result import error as _error, ok as _ok
```

导致 `ImportError`。已改为直接 import `_error, _ok`。

## 5. 验证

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

## 6. 边界

- proposals 仍做 `ctx.db.flush()`，commit 由调用方负责（原行为）；
- `run()` 仍约 730 行；
- execute/stream 未拆；
- 没有改 SSE/工具 schema。

## 7. 下一刀

W5 继续：

1. 拆 execute/validate；
2. 拆 stream/safe_emit；
3. 最后拆 `run` 阶段，保留 SSE golden。
