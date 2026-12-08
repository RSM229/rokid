# 源码级对齐 DoD 证据：多会话恢复与上下文前缀缓存

设计：`docs/源码级对齐-多会话与上下文缓存-设计Loop.md`（D5 FROZEN）
开发：`docs/源码级对齐-多会话与上下文缓存-开发Loop.md`（I0-I7）

## 1. 交付范围

### 多会话/未完成轮次

- `AgentRequestTrace` 作为运行态唯一投影；
- `agent_run_state.claim_run`：会话级短锁、request_id 幂等、running 冲突、stale 清理；
- `active_run` / `request_cancel` / `is_cancel_requested`；
- API：
  - `GET /api/agent/conversations/{id}/active-run`
  - `POST /api/agent/requests/{id}/cancel`
  - `GET /api/agent/requests?conversation_id=`
- `/agent/runtime/chat` 在 `AGENT_RUN_RECOVERY` 下 claim/replay/409/finish；
- 前端 active-run 恢复、附件请求不提前 return、stop 先 cancel。

### 上下文/前缀缓存

- 静态 system（无日期/材料/检索）；
- runtime snapshot 尾部 append，变化才写 `context/inject`；
- 会话 epoch 内稳定 tools；
- `derive_messages_rich`：tool_call/tool_result/context/inject；
- `AGENT_RICH_HISTORY` 下无 `limit=60`；
- compaction user checkpoint + tool_call shadow。

## 2. 源码锚点

| 机制 | Codex | DSH | 我们 |
|---|---|---|---|
| 运行态归属 | `thread_manager.rs:1440`；`thread_processor.rs:4809` | `agent-loop/index.ts:763`；`agent.ts:314` | `agent_run_state.py`；`agent.py` runtime |
| 未完成 turn | `turn_suspension.rs:15` | `agent-loop/index.ts:808-812` | stale + `run/stale` |
| 历史投影 | `compact.rs` ResponseItem | `session/index.ts:778-798` | `agent_session_events.py` rich |
| 动态上下文 | — | `runtime-context.ts:76-92` | `agent_runtime_prompt.py` snapshot |
| 压缩 | `compact.rs:745-859` | `region.ts:512-514` | `agent_runtime_context.py`；`compact_session` |
| 缓存键 | `PromptCacheKey:345`；`client.rs:801` | `call-config.ts:4` | `prefix_hash` request/header |

## 3. 测试证据

### core

```
files=33 ok=33 failed_files=0
cases passed=381 failed=0 errors=0
```

### frontend

```
tsc=ok
# tests 239
# pass 239
# fail 0
```

### full isolated

```
files=173 ok=170 skipped_files=3 failed_files=0
cases passed=1368 failed=0 errors=0
```

### 定向

```
tests/test_agent_run_state.py + tests/test_agent_run_api.py
11 passed

tests/test_agent_prompt_envelope.py
5 passed

tests/test_agent_session_events_rich.py
5 passed

tests/test_agent_session_events.py + rich
14 passed
```

## 4. 开关

默认全关：

```
AGENT_RUN_RECOVERY=false
AGENT_PROMPT_ENVELOPE_V2=false
AGENT_RICH_HISTORY=false
AGENT_USER_CHECKPOINT=false
AGENT_RUN_STALE_SECONDS=900
AGENT_RUN_LOCK_TIMEOUT_S=3
```

## 5. 迁移/部署

先执行：

`cloud-backend/migrations/2026-12-08_agent_run_state.sql`

再部署代码。原因：模型已引用 `cancel_requested`，旧表 SELECT 会失败。

生产执行情况（2026-12-08）：

- 表已有 `cancel_requested`；
- 已补索引 `ix_agent_request_traces_conversation_status`；
- 迁移文件已改为幂等版本并重跑验证；
- `AGENT_RUN_RECOVERY=true`，其余三项仍为 false；
- 详见 `docs/源码级对齐-生产部署记录-2026-12-08.md`。

回滚：

- 关闭四个开关；
- 回代码；
- 列/索引保留（additive）。

## 6. 已知限制

1. Phase 1 不承诺进程崩溃后续跑，只标 stale；
2. 工具副作用不保证 exactly-once；
3. 上传阶段页面销毁可能丢请求；
4. 跨副本只 observe，不接管；
5. 未按 rich messages 精确选择 compaction range；
6. 同步压缩，异步 Phase 2 未做；
7. 真机 T19 未自动执行。

## 7. 手工验收清单

1. A 会话发消息 → 立刻切 B → 回 A：active/final 可见；
2. 发图上传中切设置页 → 回 A：请求仍发出/有结果；
3. 发送中关页面/重进：active-run 可查；
4. 点停止：服务端 cancelled，不再追加 assistant；
5. 连续 3 轮文本/附件：`request/header.prefix_hash` 前三轮一致；
6. compaction 后 summary 为 user，原始事件仍可查；
7. `cached_tokens` 有值且趋势改善。
