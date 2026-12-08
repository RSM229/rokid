# 源码级对齐：多会话恢复与上下文前缀缓存（开发 Loop）

> 设计已冻结：`docs/源码级对齐-多会话与上下文缓存-设计Loop.md` §4D。
> 开发轮规则：每轮先写对齐表（源码锚点 / 设计位置 / 切片 / 不做 / 验收 / 回退），
> 再改代码；结束写证据、偏差、提交。失败立即回退。

## I0：预检、开关、迁移骨架（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | Codex `thread_manager.rs:1440` start_thread；Codex `thread_processor.rs:4809` resume_running_thread；DSH `session/index.ts:977` enter；DSH `agent-loop/index.ts:763` resume；我们 `agent_runtime.py:355 start_request` / `:432 finish_request` |
| 设计位置 | §4D.2 状态机、§4D.4 迁移、§4D.9 开关/灰度、§4D.8 开发切片 |
| 本轮切片 | 1) 设计文档冻结复核；2) 新增 4 个灰度开关 + stale/lock 配置；3) 迁移 SQL 骨架（未执行）；4) 开发 Loop 日志模板 |
| 不做 | 不改 runtime 行为；不执行迁移；不新增表；不改前端；不接 active-run |
| 验收 | core/front 基线记录；config 可导入；迁移文件语法可读；业务行为不变 |
| 回退 | 删除本提交即可；没有 DB 执行 |

### 基线

```
core suite
files=33 ok=33 skipped_files=0 failed_files=0
cases passed=381 failed=0 errors=0

frontend
tsc=ok
# tests 236
# pass 236
# fail 0
```

### 本轮改动

1. `cloud-backend/app/config.py`
   - `AGENT_RUN_RECOVERY` -> `agent_run_recovery_enabled`
   - `AGENT_PROMPT_ENVELOPE_V2` -> `agent_prompt_envelope_v2_enabled`
   - `AGENT_RICH_HISTORY` -> `agent_rich_history_enabled`
   - `AGENT_USER_CHECKPOINT` -> `agent_user_checkpoint_enabled`
   - `AGENT_RUN_STALE_SECONDS`（默认 900）
   - `AGENT_RUN_LOCK_TIMEOUT_S`（默认 3）
   - 全部默认关闭；本轮不读取。
2. `cloud-backend/migrations/2026-12-08_agent_run_state.sql`
   - `cancel_requested`
   - `(user_id, project_id, conversation_id, status, updated_at)` 索引
3. 本文件（I0 对齐表/基线）。

### 验证

- `python -m py_compile app/config.py` 通过；
- 未执行迁移，未改业务路径；
- 基线见上。

### 偏差

无。

### 下一轮 I1

- claim/lock/状态机；
- 源码锚点：Codex `thread_manager.rs:1440`、DSH `session/index.ts:977`、我们 `agent_runtime.py:355`；
- 设计：§4D.2/§4D.3/§4D.4；
- 验收：T1-T4。

## I1：claim/lock/状态机（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | Codex `thread_manager.rs:1440` start_thread / `:1283` get_thread；DSH `session/index.ts:977` enter（同 id 碰撞）；我们 `agent_session_events.py:88-121` 的 MySQL `GET_LOCK` 先例；`agent_runtime.py:355 start_request` |
| 设计位置 | §4D.2 状态机、§4D.3 API 幂等语义、§4D.4 迁移、§4D.8 I1 |
| 本轮切片 | 新增 `agent_run_state.claim_run`：会话级短锁 + 同 request_id 幂等 + running 冲突 + stale 清理；T1-T4 |
| 不做 | 不接 `/agent/runtime/chat`；不写 active-run API；不改前端；不写 cancel；不执行迁移 |
| 验收 | T1 并发只一个 claimed；T2 completed 回放；T3 running/waiting/failed 分支；T4 stale -> failed(stale) 后允许新 run |
| 回退 | 删除 `agent_run_state.py` 与测试；没有业务接线，无行为变化 |

### 实现约束

- 锁 key：`gdjl:runlock:{user_id}:{project_scope}:{conversation_id}`；
- Redis `SET NX PX 8000`；MySQL `GET_LOCK`；SQLite 进程内 `asyncio.Lock`；
- 锁只覆盖 claim，不覆盖整个 run；
- `waiting` 视为可回放终态，不算 active；
- stale 只标 `failed + error_stage=stale`，不删除 trace。

### 验证

见 `tests/test_agent_run_state.py`。

```
pytest tests/test_agent_run_state.py
6 passed
```

```
core suite
files=33 ok=33 failed_files=0
cases passed=381 failed=0 errors=0
```

### 偏差

- active trace 查询限定同 endpoint（`/api/agent/runtime/chat`），避免 progress trace 误当运行态；
- SQLite 进程锁 key 加 loop id，避免测试多事件循环复用旧 `asyncio.Lock`；
- `_stale_before` 未使用，已删除。

## I2：trace finish/replay/active-run/cancel（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | Codex `thread_processor.rs:4809` resume/attach；DSH `agent-loop/index.ts:763` resume；我们 `agent_runtime.py:432 finish_request`、`agent_requests.py:35` 列表 |
| 设计位置 | §4D.3 API/幂等、§4D.4 迁移、§4D.7 T2/T3/T5/T6/T7/T8 |
| 本轮切片 | 1) `cancel_requested` 模型字段；2) active-run/cancel 服务；3) `/conversations/{id}/active-run`、`/requests/{id}/cancel`、列表 conversation 过滤；4) runtime 入口 claim/回放/409/finish；5) runtime cancel 检查 |
| 不做 | 前端；stream 入口；durable worker；跨副本接管；tool receipt exactly-once |
| 验收 | 定向 11 passed；core 381 |
| 回退 | 关闭 `AGENT_RUN_RECOVERY`；迁移不回滚；代码可回退 |

### 改动

- `app/models/agent_draft.py`：`AgentRequestTrace.cancel_requested`。
- `app/services/agent_run_state.py`：
  - `active_run`（running + endpoint 过滤 + stale 清理）；
  - `request_cancel`（owner/project；终态不变）；
  - `is_cancel_requested`；
  - `RunCancelled`。
- `app/services/agent_runtime.py`：
  - `finish_request` 支持 `cancelled/waiting`；
  - result_json 256KB 上限 + `truncated`；
  - `trace_payload` 增加 `conversation_id/stale`；
  - `list_request_traces` 支持 conversation 过滤。
- `app/routers/agent_requests.py`：
  - active-run、cancel 路由；
  - `/requests?conversation_id=`。
- `app/routers/agent.py`：
  - flag 开启时 claim -> replay/409 -> run -> finish；
  - `RunCancelled` -> finish(cancelled)；
  - 异常 -> finish(failed)。
- `app/services/agent_runtime_v2.py`：
  - 每 step 检查 cancel 标志；
  - `RunCancelled` 专用分支，写 `turn/end(reason=cancelled)` 后上抛。

### 验证

```
pytest tests/test_agent_run_state.py tests/test_agent_run_api.py
11 passed

core suite
files=33 ok=33 failed_files=0
cases passed=381 failed=0 errors=0
```

### 偏差/限制

- active-run 直接按 trace 的 user/project/conversation 过滤，没有额外 `agent_scope` 查询；trace 本身是权威投影。
- progress 建 trace 的 conversation scope 仍未完全校验（T8 部分）；active-run 只认 runtime endpoint。
- runtime 只接非 stream `/runtime/chat`；stream 入口待后续。
- cancel 只在 step 边界生效；工具执行中不可强杀。
- **部署前置**：模型已引用 `cancel_requested`，生产必须先执行 `2026-12-08_agent_run_state.sql`，否则旧表 SELECT 会失败；开关默认关闭不代表列可缺。

### 下一轮 I3

- 前端 detail+active-run、切会话/onShow/onUnload、取消 early return；
- 源码锚点：DSH `agent.ts:314`；我们 `index.ts:1033/1051/1829`；
- 设计：§4D.3；
- 验收：T15-T18。

## I3：前端 active-run/切会话/取消（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | DSH `agent.ts:314` turn 服务端执行；DSH `agent.ts:188` cancel；我们 `index.ts:1033 onHide`、`:1051 onUnload`、附件发送守卫 |
| 设计位置 | §4D.3 active-run/取消、§4D.7 T15-T18 |
| 本轮切片 | active-run 类型/刷新、detail 合并、onShow 重新拉、附件始终 POST、stopGeneration 先 cancel、源码契约测试 |
| 不做 | 真机 e2e；stream；上传阶段断网恢复；跨设备手工验证 |
| 验收 | tsc + frontend 239；core 未变 |
| 回退 | 删除前端改动；服务端 flag 仍未开启 |

### 改动

- `index.ts`
  - `ActiveRunResponse`；
  - `refreshActiveRun(conversationId)`：GET active-run，running 时建/补齐 progress 占位并 poll；
  - `applyConversationDetail` / `loadHistoryItem` / `onShow` 接 active-run；
  - `sendRuntimeAttachments`：删除请求前提前 return，请求始终发出，UI 写入才受 `isActiveConversation` 控制；
  - `stopGeneration` 改 async：先 `POST cancel`，再本地 abort；
  - `cancelAgentRequest` helper。
- `tests/agent-active-run.test.cjs`：源码契约 3 条。

### 验证

```
npx tsc --noEmit
通过

npm test
# tests 239
# pass 239
# fail 0
```

### 偏差/限制

- 前端契约测试是源码级，不是真机/页面级；
- active-run 只在 `remoteConversationId` 存在时 onShow 刷新；
- 上传阶段用户点停止时还没有 trace，cancel 可能无处可发；上传完成后请求仍会发出；
- 未验证 `redirectTo` 销毁时传输层行为（T19）。

### 下一轮 I4

- PromptEnvelope：静态 system、runtime snapshot、稳定 tools；
- 源码锚点：DSH `runtime-context.ts:76`、Codex `PromptCacheKey:345`、我们 `agent_runtime_prompt.py:20/56`、`agent_runtime_v2.py:289-324`；
- 设计 §4D.5；
- 验收 T9-T11。

## I4：PromptEnvelope / 稳定 tools（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | DSH `runtime-context.ts:76-92`（变化才 append user snapshot）；Codex `thread_manager.rs:345` / `client.rs:801`（会话级 cache key）；我们 `agent_runtime_prompt.py:20/56`、`agent_runtime_v2.py:289-324` |
| 设计位置 | §4D.5 PromptEnvelope、§4D.7 T9-T11 |
| 本轮切片 | 静态 system、runtime snapshot 纯函数、稳定 tools、消息顺序 builder、prefix hash 记录 |
| 不做 | rich history（I5）；compaction（I6）；flag 默认关闭 |
| 验收 | 定向 5 passed；core 381 |
| 回退 | 关闭 `AGENT_PROMPT_ENVELOPE_V2`，回到旧拼装 |

### 改动

- `agent_runtime_prompt.py`：
  - `_STATIC_SYSTEM_TEMPLATE`：移除 `今天是 {today}`；
  - `runtime_snapshot(...)`：日期/research/structured；
  - `stable_available_schemas(user)`：会话 epoch 内不按附件/query 增删；
  - `build_prompt_messages(...)`：system -> history -> user -> snapshot；
  - `prefix_hash(...)`：canonical JSON hash。
- `agent_runtime_v2.py`：
  - `prompt_v2` 开关；
  - 静态 system + skill catalog；
  - research/prefill/material/form 移到 snapshot；
  - snapshot 变化才 append，并写 `context/inject` + `snapshot_hash`；
  - `simple_chat` 在 flag 下禁用；
  - tools 用 `stable_available_schemas`；
  - `request/header` 记录 `prefix_hash`。
- `tests/test_agent_prompt_envelope.py`：5 条纯函数/顺序测试。

### 验证

```
pytest tests/test_agent_prompt_envelope.py
5 passed

core suite
files=33 ok=33 failed_files=0
cases passed=381 failed=0 errors=0
```

### 偏差/限制

- skill catalog 仍在 system；若目录变化会使前缀变一次。
- MCP schemas 仍按发现结果追加，可能变化；后续可纳入 epoch。
- `context/inject` 尚未进入 `SURFACE_TYPES`；flag 开启时“未变化的 snapshot”不会进入历史（I5 修）。
- flag 默认关闭，旧路径行为不变。

### 下一轮 I5

- rich history：`assistant/tool_call`、`tool/result`、`context/inject` 进入 surface；
- 去掉 `limit=60`；
- compaction checkpoint 改 user（I6）；
- 源码锚点：DSH `deriveMessages:778`；我们 `agent_session_events.py:25/170/193`。

## I5：rich history（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | DSH `packages/core/session/src/index.ts:778-798` deriveMessages 增量全量；Codex `compact.rs` ResponseItem 保留 tool call/result；我们 `agent_session_events.py:25/170/193`、runtime 632-643 |
| 设计位置 | §4D.5 rich history、§4D.7 T12 |
| 本轮切片 | `derive_messages_rich`；tool_call/tool_result/context/inject；旧事件 fallback；runtime rich flag；tool_call_id 落库 |
| 不做 | compaction 角色（I6）；SURFACE_TYPES 旧路径改造；flag 默认关闭 |
| 验收 | 定向 5 passed；core 381 |
| 回退 | 关闭 `AGENT_RICH_HISTORY`，回 `derive_messages(limit=60)` |

### 改动

- `agent_session_events.py`
  - `derive_messages_rich`：
    - `user/message`/`assistant/message`；
    - `assistant/tool_call` -> assistant + `tool_calls`；
    - `tool/result` -> `role=tool` + `tool_call_id`；
    - `context/inject` -> user snapshot；
    - `session/compact`：有 `checkpoint_id` 为 user，旧摘要为 assistant；
    - 无 id 旧事件按 seq/pending 配对；
    - 默认不截断。
- `agent_runtime_v2.py`
  - `AGENT_RICH_HISTORY` 下使用 rich derive；
  - assistant/tool_call、tool/result 写入 `tool_call_id`。
- `tests/test_agent_session_events_rich.py`：5 条。

### 验证

```
pytest tests/test_agent_session_events_rich.py
5 passed

core suite
files=33 ok=33 failed_files=0
cases passed=381 failed=0 errors=0
```

### 偏差/限制

- 没有改 `SURFACE_TYPES`，旧 `derive_messages` 路径保持原样；rich 是独立投影。
- `context/inject` 会保留所有历史 snapshot；后 snapshot 文本声明 supersedes，符合 DSH 语义。
- rich flag 默认关闭；旧路径仍 `limit=60`。
- compaction 仍走旧 surface/摘要，I6 对齐。

### 下一轮 I6

- compaction：user checkpoint、rich messages、tool pair、无滑窗；
- 源码锚点：DSH `region.ts:512-514`、Codex `compact.rs:745-859`；我们 `agent_runtime_context.py:32`、`agent_session_events.py:170/193`。

## I6：compaction user checkpoint / tool-call shadow（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | DSH `region.ts:512-514` user checkpoint + surface replace；Codex `compact.rs:745-859` retained + summary；我们 `agent_runtime_context.py:32`、`agent_session_events.py:170/193/400-462` |
| 设计位置 | §4D.6、§4D.7 T13/T14 |
| 本轮切片 | checkpoint role 参数、summary 投影读 role、assistant/tool_call 一并 shadow、runtime flag 接线 |
| 不做 | 完整 rich range 选择；异步压缩；Phase 2 |
| 验收 | 定向 14 passed；core 381 |
| 回退 | 关闭 `AGENT_USER_CHECKPOINT`，summary 仍 assistant；代码可回退 |

### 改动

- `agent_session_events.compact_session(... checkpoint_role="assistant")`
  - 写 `data["role"]`；
  - shadow 条件增加 `assistant/tool_call`，避免压缩后留下孤立 tool call。
- `derive_surface`：
  - summary 的 role 读 `data["role"]`，旧数据无 role 回退 assistant。
- `derive_messages_rich`：
  - compact 的 role 优先读 `data["role"]`，旧 checkpoint 回退按 checkpoint_id。
- `agent_runtime_context`：
  - `AGENT_USER_CHECKPOINT` 开启时 `checkpoint_role="user"`，fallback 同样。

### 验证

```
pytest tests/test_agent_session_events.py tests/test_agent_session_events_rich.py
14 passed

core suite
files=33 ok=33 failed_files=0
cases passed=381 failed=0 errors=0
```

### 偏差/限制

- 仍未按 rich messages 精确选择 range；retained 仍来自 surface 尾部。
- 压缩摘要输入仍是 surface 文本，不含 tool result 全文；tool call 只保证被 shadow，不保证配对保留。
- 同步压缩；异步 Phase 2 未做。
- `AGENT_USER_CHECKPOINT` 默认关闭。

### 下一轮 I7

- 回归：core/full/front；
- 灰度开关演练、DoD；
- 真机 T19 未能自动执行，记录手工清单。

## I7：回归/DoD（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | 全部 D0-D5 / I0-I6 锚点复读 |
| 设计位置 | §4D.7 T20、§4D.9 灰度、§4D.10 风险 |
| 本轮切片 | full/core/front 回归；公开端点/nameerror 修复；DoD 证据 |
| 不做 | 生产迁移执行；生产部署；真机 T19 |
| 验收 | full 0 failed；core 381；front 239 |
| 回退 | 关四个开关；回代码 |

### 回归中发现并修复

1. `tests/test_public_endpoints.py` 失败：`GET /api/watermark/weather` 新增后无鉴权。
   - 水印相机页登录后调用；
   - 已加 `Depends(get_current_user)`，避免匿名刷外部天气额度。
2. `test_nameerror_regression` 失败：
   - `agent_runtime_v2.py` 使用 `hashlib` / `agent_run_state` 但顶层未 import；
   - 已补顶层 import。

### 最终证据

```
full isolated
files=173 ok=170 skipped_files=3 failed_files=0
cases passed=1368 failed=0 errors=0

core
files=33 ok=33 failed_files=0
cases passed=381 failed=0 errors=0

frontend
tsc=ok
# tests 239
# pass 239
# fail 0
```

### 偏差/限制

- 生产迁移未执行；部署前必须先跑 `2026-12-08_agent_run_state.sql`。
- 四个开关默认关闭，未做生产灰度。
- 真机 T19（settings 切换、redirectTo 销毁、跨设备）仍需手工验收。
- Phase 1 仍不承诺进程崩溃续跑；工具副作用非 exactly-once。

### 结论

源码级对齐开发 Loop I0-I7 完成；代码、测试、设计/开发/DoD 文档已推送。
