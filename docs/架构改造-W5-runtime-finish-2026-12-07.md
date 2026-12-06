# W5 第五刀：runtime 收尾 helper 拆分（2026-12-07）

## 1. 目标

把 runtime 收尾/会话事件 helper 从 `agent_runtime_v2` 拆出，
让 v2 只保留 `run()` 编排入口。

## 2. 改动

新模块 `app/services/agent_runtime_finish.py`：

- `_step_end`
- `_filter_citations`
- `_from_tool_result`
- `_finish`

依赖：agent_session_events、claim_gate、AsyncSession/User。

v2 保留 alias，run 逻辑不变。

## 3. 规模

```
agent_runtime_v2.py 950 → 865（-85）
funcs 5 → 1（只剩 run）
```

runtime 拆分累计：

```
1599 → 865（-734）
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

- `run()` 仍约 729 行，是唯一编排入口；
- 没有按行号硬拆 run 的阶段；
- SSE 事件顺序未变；
- registry/tools 未动。

## 6. 下一刀

W5 的辅助逻辑已基本拆完。下一步二选一：

1. 继续拆 `run()` 内部阶段（高风险，需要 SSE golden）；
2. 先做 W7 API/SSE golden，再回来拆 run；
3. 或进入 W6 前端。

按“先有 golden 再拆高风险”的原则，建议先做 W7 golden 基座。
