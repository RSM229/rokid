# 源码级对齐：多会话恢复与上下文前缀缓存（设计 Loop）

> 目标：不是“再发明一套”，而是把 Codex / DSH 已经验证的机制，按本项目
> FastAPI + MySQL + 微信小程序的约束做**等价实现**。
>
> 本文件是设计 Loop 的唯一主文档；每轮先读本文件与状态账本，再读源码锚点，
> 然后提出/反驳/修正。设计冻结前不写业务代码。

## 0. Loop 契约

### 0.1 设计 Loop（D 轮）

每轮固定顺序：

1. 复核上一轮结论与未决 objection；
2. 重读源码锚点（Codex / DSH / 我们）；
3. 提出本轮设计增量；
4. 红队反驳（并发、故障、跨端、缓存、兼容、回滚）；
5. 逐条修正或明确接受风险；
6. 更新本文件 + 状态账本；
7. 不写业务代码，只允许设计/文档提交。

轮次：

- D0 Frame + v0（本文件）
- D1 并发/持久性/多副本反驳
- D2 前端生命周期/小程序页面栈反驳
- D3 前缀缓存/压缩正确性反驳
- D4 权限/幂等/安全/回滚反驳
- D5 收敛冻结（ADR + API/DB/测试/发布）

冻结条件：

- 所有 High/Critical objection 有结论（修复或明确接受）；
- API、DB、状态机、失败路径、测试、回退全部写死；
- 每条设计决策能指到源码锚点或本项目约束；
- 不再出现“实现时再说”。

### 0.2 开发 Loop（I 轮）

每轮开头必须写“对齐表”：

```
源码锚点：<file:line> ...
设计文档：<section/id> ...
本轮切片：
不做：
验收：
```

然后才改代码。每轮结束：

- 测试证据（core/full/frontend/定向）；
- 源码/设计偏差（若有，先改设计再改代码）；
- 文档与提交；
- 失败立即回退（feature flag / revert）。

开发轮次（暂定，冻结时确认）：

- I0 基线、开关、测试骨架
- I1 运行态注册表 + active-run API
- I2 前端恢复/切会话/页面销毁
- I3 PromptEnvelope 稳定前缀
- I4 compaction checkpoint 对齐
- I5 回归、灰度、DoD

## 1. 范围与非目标

### 1.1 范围

A. 多会话/未完成轮次：

- 同一会话同时最多一个 active run；
- 用户切到别的会话、设置页、页面销毁后，run 不被 UI 误取消；
- 回到会话/换设备/刷新后，能看到 active run 的进度或最终结果；
- 显式“停止生成”才取消；
- 进程重启/任务丢失时，不留下永久 running。

B. 上下文与前缀缓存：

- system/tools 前缀在一个会话 epoch 内稳定；
- 历史 append-only，不用每轮滑窗；
- 动态上下文（日期、资料检索、预填、附件块）放在历史尾部，不在 system 头部；
- compaction 使用 user checkpoint 替换区间；
- 可观测 `cached_tokens`。

### 1.2 非目标

- 不复制 Codex 的 Rust worker/多 agent 调度；
- 不引入新的消息队列/Redis Streams（除非 D4 证明必须）；
- 不改小程序 UI 视觉；
- 不做破坏性 DB 迁移；
- 不一次性重写 runtime；按切片兼容旧接口。

## 2. 源码锚点（设计依据）

### 2.1 Codex

| 机制 | 源码 |
|---|---|
| live thread 注册表 | `codex-rs/core/src/thread_manager.rs:328` `ThreadManager`；`:1440` `start_thread`；`:1283` `get_thread` |
| 运行中线程 resume | `codex-rs/app-server/src/request_processors/thread_processor.rs:4809` `resume_running_thread`；`:5006-5015` `thread_state_manager.thread_state` + `ensure_listener_task_running` |
| resume 原子订阅 | `codex-rs/app-server/src/thread_state.rs:50` `PendingThreadResumeRequest`；`:117` `ThreadState` |
| 未完成 turn suspension | `codex-rs/core/src/session/turn_suspension.rs:15-123` `suspend_turn_and_shutdown` |
| 异步压缩状态机 | `codex-rs/core/src/session/async_compaction.rs:33` `AsyncCompactionState`；`:54` `maybe_start`；`:156` `take_ready`；`:177` `wait_for_pending` |
| 缓存键 | `codex-rs/core/src/thread_manager.rs:345` `PromptCacheKey`；`codex-rs/core/src/client.rs:801-822` `prompt_cache_key` / `session_derived_cache_key` |
| 压缩后前缀 | `codex-rs/core/src/compact.rs:107-121` `assemble_compaction_history`；`:745-859` `build_compacted_history_with_limit`（summary 作为最后 user fragment） |

### 2.2 DSH

| 机制 | 源码 |
|---|---|
| AgentLoop 生命周期 | `packages/core/agent-loop/src/index.ts:672` `create`；`:763` `resume`；`:808-812` `interruptedTurnClosers` |
| Agent turn 状态机 | `packages/core/agent-loop/src/agent.ts:153` `status`；`:188` `cancel`；`:314-419` `turn()`（append turn/step/end） |
| Session 单写者/落盘 | `packages/core/session/src/index.ts:977` `enter`；`:1088` `flush` |
| 历史增量派生 | `packages/core/session/src/index.ts:778-798` `deriveMessages`（append-only 增量缓存） |
| 动态上下文快照 | `packages/core/agent-loop/src/runtime-context.ts:36-92` `RuntimeContextProjection.project`（变化才 append user message） |
| 自动/手动压缩 | `packages/compaction/compaction-basic/src/index.ts:322` `compactIfNeeded`；`:346` `compactPressure`；`:437` `compactNow` |
| 压缩替换语义 | `packages/compaction/compaction-basic/src/region.ts:512-514` user checkpoint + `surfaceOp replace` |
| 请求配置/epoch | `packages/llm/llm/src/call-config.ts:4`（provider/model/reasoning 影响 cache reuse） |

### 2.3 我们

| 机制 | 源码 |
|---|---|
| 单页面消息/loading | `wechat-miniprogram/miniprogram/pages/agent/index.ts` `data.messages` / `data.loading` |
| 切换守卫 | 同文件 `isActiveConversation`；`:1829` 上传后提前 return；`:1853` 响应后 return；`:4325/4336/4360` 文本流守卫 |
| 页面隐藏/销毁 | 同文件 `:1033 onHide` 停轮询；`:1051 onUnload` 不 abort；`:4392 stopGeneration` 才 abort |
| 会话恢复 | 同文件 `:1449 applyConversationDetail`；`:1267 resumeAgentProgress` |
| trace 表 | `cloud-backend/app/models/agent_draft.py:158` `AgentRequestTrace`（已有 `conversation_id/status/current_stage/stages_json`） |
| 请求 trace | `cloud-backend/app/services/agent_runtime.py:355 start_request`；`:432 finish_request`；`:179 trace_payload`（未返回 conversation_id） |
| 请求列表 | `cloud-backend/app/routers/agent_requests.py:35 /agent/requests` |
| 压缩入口 | `cloud-backend/app/services/agent_runtime_context.py:15/32 maybe_compact_context` |
| 历史滑窗 | `cloud-backend/app/services/agent_runtime_v2.py:242 derive_messages(limit=60)`；`agent_session_events.py:193 surface[-limit:]` |
| system 动态拼接 | `cloud-backend/app/services/agent_runtime_v2.py:289-324`；`agent_runtime_prompt.py:20/56` 日期；`:145-171` 工具集合 |
| compaction 摘要角色 | `cloud-backend/app/services/agent_session_events.py:170-177`（assistant） |
| 缓存指标 | `cloud-backend/app/services/model_gateway.py:358-371`（读 cached_tokens） |

## 3. 设计 v0

### 3.1 状态机（run）

```
queued -> running -> waiting -> running -> completed
                    \-> failed
                    \-> cancelled
queued/running --stale--> failed(stale)
```

约束：

- key = `(user_id, project_id, conversation_id)` 同时最多一个非终态 run；
- run 由服务端持有，不由页面持有；
- `request_id` 是幂等键；重复提交同 id 返回现有状态；
- `updated_at` 作为 heartbeat；超过 TTL 未更新视为 stale；
- 终态写 `finished_at`，并保证 assistant 消息/`turn/end` 只落一次。

### 3.2 服务端最小实现（Phase 1）

不引入新队列，复用现有 `AgentRequestTrace`：

- `/agent/chat` 仍是同步接口，兼容前端；
- runtime 执行从“HTTP 请求生命周期”解耦为 `asyncio` task（同进程）；
- task 内持续更新 trace/progress；
- 客户端断开不影响 task；页面重新进入通过 trace 查询；
- 进程重启后 task 丢失：启动/查询时把超过 TTL 的 running 标记 failed(stale)，补 `turn/end`；
- 多副本：trace 在 DB，任何副本可查询；运行 task 只在发起副本；取消通过 DB `cancel_requested`（新增列）轮询。

> Phase 1 明确不是 Codex 的 worker 恢复；它解决“UI 切走/页面销毁/换设备观察”，
> 不解决“进程崩溃后继续执行”。Phase 2 才做 durable worker/queue。

### 3.3 API

新增/扩展：

```
GET /agent/conversations/{conversation_id}/active-run
  -> {request_id,status,current_stage,progress_events,updated_at,stale}
GET /agent/requests?conversation_id=...
POST /agent/requests/{request_id}/cancel
```

兼容：

- 保留 `/agent/requests` 原行为；
- `trace_payload` 增加 `conversation_id`、`stale`；
- progress batch 不变。

### 3.4 前端

- 发送时捕获 `conversationId`；请求**始终发出**，`isActiveConversation` 只决定 UI 是否写入；
- 打开会话：detail + active-run；有 active run 就建占位并 poll；
- 页面隐藏：停 poll，不取消；页面显示：重新查 active-run 并 poll；
- 页面销毁/重进：新页面查 active-run，不依赖本地 request_id；
- 显式停止：调用 cancel API + 本地 abort；
- 同会话 loading 由 active-run 状态驱动，不用全局单 bool 猜。

### 3.5 PromptEnvelope（前缀稳定）

请求固定为：

```
[static system prompt]
[static tool schemas]
[append-only history]
[optional runtime-context user snapshot]  # 变化才 append
[user message + attachment block]         # 本轮输入
```

规则：

- system 不放日期、research、prefill、material、附件块；
- 日期/环境/资料检索/结构化预填 → runtime snapshot；
- snapshot 记录 hash/seq；相同不重复 append；
- tools 在会话 epoch 内稳定：按权限过滤一次；附件工具始终可用（执行时校验），不再按消息增删；query_only 不改 schema；
- history 全量 derive，不 `limit=60`；compaction 控制大小；
- compaction summary 作为 **user checkpoint** 替换区间；原始事件保留；
- 压缩后新消息 append，不重写旧前缀。

### 3.6 验收

1. 同会话并发两次发送：第二次 409/attach，不产生双写；
2. A 会话运行中切 B 再回 A：能看到 running/final，A 的 run 未丢；
3. 页面销毁后重进：active-run 可查；
4. 进程重启后 stale run 被标 failed，不永久 running；
5. 显式取消后状态 cancelled，assistant 不再追加；
6. 同一会话连续 3 轮（无 compaction）：system/tools/历史前缀 hash 不变，只追加；
7. 有附件轮/纯文本轮 tools hash 不变；
8. compaction 后 summary 为 user，原始事件仍在；
9. `cached_tokens/prompt_tokens` 有基线对比；
10. 全量隔离/core/front 绿。

## 4. D1 反驳与 v1 修正

### O1（Critical）Phase 1 的 asyncio task 在 3 副本/重启下不可恢复

反驳：HTTP handler 创建 task，进程崩溃即丢；多副本查询只能看 trace，不能恢复执行。
原 v0 说“run 由服务端持有”，容易被误解为 durable。

修正 v1：

- Phase 1 明确为 **observe/reconnect + 防误取消**，不承诺崩溃续跑；
- stale 检测必须落 `failed(stale)`，不能永久 running；
- Phase 2 才引入 durable worker（独立进程轮询 `queued` run 或队列），并在设计中单列；
- 文档/验收不得声称“进程重启继续”。

### O2（Critical）同会话并发检查不是原子的

反驳：`SELECT running` 再 `INSERT` 在两个副本会竞态。

修正 v1：

- 用会话级 DB 锁：`AgentConversationMemory` 行 `SELECT ... FOR UPDATE`（或新增 `active_run_id` 列 + 唯一约束方案）包住 “检查+创建”；
- 无 memory 行时先 upsert 占位；
- 备选 Redis `SET NX`，但 Phase 1 优先 DB，避免新依赖。

### O3（High）trace_payload 不返回 conversation_id，前端无法过滤

修正 v1：payload 增加 `conversation_id`；`/agent/requests` 支持 `conversation_id` 参数；active-run 直接按 conversation 查。

### O4（High）`sendRuntimeAttachments` 上传后提前 return 会丢轮

修正 v1：删除该 return 对请求的控制；上传完始终 POST；只在 patch/loading/finish 时判断 active。

### O5（High）动态 snapshot 放在 history 尾部仍会改变“下一轮前缀”吗？

反驳：append-only 下，上一轮请求的完整前缀是 `system+tools+history_old+runtime_old+user_old`；下一轮请求包含此前全部字节，再加 `runtime_new+user_new`。只要**旧字节不变**，前缀仍命中；snapshot 变化只影响新增尾部。
但若 snapshot 在历史中间插入/替换，会破坏。修正 v1：snapshot 只 append 到尾部，不 replace 旧消息；compaction 除外。

### O6（High）tools 稳定 superset 会扩大权限面

修正 v1：schema 稳定；执行入口仍按 `ToolContext`/permission 二次校验；不因为 schema 存在就可执行。附件工具始终下发，但无附件时执行返回明确错误。

### O7（Medium）`simple_chat` 快速路径会切换 system/tools

修正 v1：取消“同一会话内 simple/full 切换”；simple 只用于无历史首轮，且使用同一静态 system/tools；或者把 greeting 快速回复放独立 endpoint，不进 runtime 前缀。

### O8（Medium）compaction summary 角色

修正 v1：checkpoint 使用 user 角色 + 明确 `【会话压缩 checkpoint】` 标记；保留 `shadowed_seqs`；不冒充 assistant 回答。

### O9（Medium）compaction 同步阻塞

修正 v1：设计保留“预压缩”接口，Phase 1 可同步但必须在 token 阈值触发、且限时；Phase 2 异步预压缩。验收记录延迟。

### O10（Medium）stale TTL 与长任务

修正 v1：heartbeat 由 runtime 每步更新；TTL 大于模型最大超时；前端看到 stale 先查一次，不立即判失败。

## 4A. D2：锁、schema、API 与前端生命周期（v2）

### 4A.1 本轮源码复核

新增依据：

- DSH 单写者：`packages/core/session/src/index.ts:977` `enter` 的同 id 碰撞检查；`:1088` `flush`。
- Codex 运行态注册：`codex-rs/core/src/thread_manager.rs:328` / `:1440`；app-server 附着：`thread_processor.rs:4809`、`thread_state.rs:50`。
- 本项目的 DB 锁先例：`cloud-backend/app/services/agent_session_events.py:88-121` 已用 MySQL `GET_LOCK` + `RELEASE_LOCK` 跨事务串行化 seq。
- 本项目已有 Redis：`cloud-backend/app/services/agent_seq.py:39-65`；`config.py:317`。

结论：不必新造锁服务；复用 Redis/MySQL 锁，`AgentRequestTrace` 作为唯一运行态投影。

### 4A.2 D2 反驳

#### O11（Critical）只靠 trace 查询仍有竞态

`SELECT running` 与 `INSERT trace` 之间，两个副本都能通过。

修正 v2：

- 先获取**会话级短锁**，再查/建 trace；
- 锁只保护“检查 + 创建”，不覆盖整个 run；
- Redis 可用：`SET gdjl:runlock:{user}:{scope}:{conversation} {request_id} NX PX 8000`；
- Redis 不可用且 MySQL：复用 `GET_LOCK` 模式，key 用 SHA1；
- SQLite 测试：进程内 `asyncio.Lock` map（仅测试/单进程）；
- 锁获取失败：**fail closed**，返回 503/409，不允许并发双跑。

#### O12（Critical）stale 判断与锁顺序

修正 v2：

- 锁内先查 active trace；
- 若 `updated_at` 超过 `RUN_STALE_SECONDS`（默认 900），标 `failed`，`error_stage='stale'`，追加 `run/stale` 事件，再允许新 run；
- 不做“先标 stale 再抢锁”，避免双标；
- heartbeat：runtime 每步/每 progress 更新 `updated_at`；不新增 heartbeat 列。

#### O13（High）active-run 查询没有合适索引

现有 `AgentRequestTrace` 只有 `(user_id, project_id)` 和 `request_id` 唯一索引。

修正 v2：新增索引：

```sql
CREATE INDEX ix_agent_request_traces_conversation_status
  ON agent_request_traces (user_id, project_id, conversation_id, status, updated_at);
```

`project_id` 为 NULL 时查询用 `IS NULL`；索引仍可用前缀列。

#### O14（High）前端页面销毁时传输层可能 abort

微信 `redirectTo` 销毁页面时，不能假设 fetch 一定继续。

修正 v2：

- 设计目标改为“**可观察、可恢复、不误取消**”，不承诺传输层一定续跑；
- 页面销毁后重进：active-run 查询 trace；
- 若 trace 因传输中断停在 running，TTL 后 stale；
- 需要真机测试 `redirectTo` 行为，结果写入设计；
- 真正“客户端上传后服务端继续执行”只能在服务端已接收请求后成立，上传阶段仍是客户端责任。

#### O15（High）request_id 幂等

`AgentRequestTrace.request_id` 已唯一。

修正 v2：

- 同 request_id 已存在：返回现有 trace，不新建 task；
- 若已终态：返回终态，不重复执行；
- 前端重试沿用 request_id 或换新 id，需明确。

#### O16（Medium）取消语义

现有 trace 没有取消标志；`finish_request` 只把 failed 特殊处理，其余 completed。

修正 v2：

- 新增 `cancel_requested BOOLEAN NOT NULL DEFAULT 0`；
- `POST /agent/requests/{id}/cancel` 置 1；
- runtime 在每个 step 边界检查；命中则 `finish_request(status='cancelled')`，不再 append assistant；
- 前端 `stopGeneration` 调 cancel API，再 abort 本地请求；
- `finish_request` 增加 cancelled 分支，`finished_at` 正常写。

#### O17（Medium）active-run 返回 progress 过大

修正 v2：

- active-run 只返回最近 100 条 progress；
- 需要更早进度走 `/agent/requests/{id}?after_sequence=`；
- 返回 `latest_progress_sequence` 供前端增量。

#### O18（Medium）前端只靠本地 progress 不够

修正 v2：

- 打开会话：`detail` 与 `active-run` 并行请求；
- active-run 存在：构造 progress 占位（request_id 来自服务端），再 poll；
- 本地 progress 仅作 fallback；
- `onShow` 重新拉 active-run，不只 `resumeAgentProgress` 本地消息；
- 保留 `isActiveConversation` 只控制 UI 写入。

#### O19（Medium）多副本下 active-run 查询到 running，但 task 在别的副本

修正 v2：

- Phase 1 明确“观察，不附着执行”；
- 前端 poll trace/progress，不尝试控制别的副本 task；
- 取消通过 DB flag，由运行副本轮询；
- Phase 2 durable worker 才解决跨副本接管。

### 4A.3 v2 状态与锁（定稿候选）

```
acquire_lock(user, project, conversation)
  -> active trace?
       same request_id -> return existing
       nonterminal     -> 409 {request_id,status}
       stale           -> mark failed(stale), append run/stale
  -> create trace(status=running, request_id)
release_lock
create detached task; await shield
```

- 锁 TTL 8s；获取超时 3s；release 用 compare-and-delete（Redis Lua）或 `RELEASE_LOCK`。
- 任务注册表仅进程内，防 GC；不跨副本。
- trace 是唯一事实源；task 崩溃后 stale 清理。
- 终态：`completed/failed/cancelled`；stale 写 `failed + error_stage=stale`。

### 4A.4 API 契约（v2）

```
GET /agent/conversations/{conversation_id}/active-run
200 {
  "active": true|false,
  "run": null | {
    "request_id": str,
    "status": "running|waiting|completed|failed|cancelled",
    "current_stage": str,
    "started_at": iso,
    "updated_at": iso,
    "stale": bool,
    "progress_events": [...最多100],
    "latest_progress_sequence": int
  }
}
```

```
GET /agent/requests?conversation_id=...&limit=20
```

`trace_payload` 增加：

```json
{"conversation_id": "...", "stale": false}
```

```
POST /agent/requests/{request_id}/cancel
-> {"request_id":..., "status":"cancelling|cancelled"}
```

### 4A.5 迁移（expand-contract）

新增迁移文件：

`cloud-backend/migrations/2026-12-08_agent_run_state.sql`

```sql
ALTER TABLE agent_request_traces
  ADD COLUMN cancel_requested TINYINT(1) NOT NULL DEFAULT 0;

CREATE INDEX ix_agent_request_traces_conversation_status
  ON agent_request_traces
  (user_id, project_id, conversation_id, status, updated_at);
```

顺序：

1. 先执行迁移（只加列/索引，向后兼容）；
2. 再部署读写 `cancel_requested` 的代码；
3. 回滚只回代码，不回滚列/索引；
4. SQLite 测试用 `create_all`，模型字段同步。

不新增 `agent_runs` 表；`AgentRequestTrace` 继续作为唯一 trace/run 投影。

### 4A.6 前端生命周期（v2）

- `loadHistoryItem` / `restoreLatestConversation`：
  - detail + `GET active-run` 并行；
  - active-run 存在则构造占位（服务端 request_id），`resumeAgentProgress` 改为接受外部 request_id；
- `onShow`：调 `refreshActiveRun()`，不只看本地 messages；
- `onHide`：停 poll，**不 cancel**；
- `onUnload`：不 abort；重进走 active-run；
- `sendRuntimeAttachments`：删除 `:1829` 的提前 return；上传完始终 POST；
- `stopGeneration`：先 `POST cancel`，再 abort；
- `isActiveConversation` 只包 UI 写入（patch/add/finish/loading），不包请求发送；
- 本地 `localSessionMessages` 继续作 fallback，不作事实源。

### 4A.7 D2 后的未决（进入 D3）

1. Redis 不可用且 MySQL `GET_LOCK` 也失败时，fail closed 的 HTTP 码/重试语义。
2. `updated_at` 心跳更新频率与 DB 写放大（每步 vs 每 progress batch）。
3. 同会话 `waiting`（等待用户补充）是否算 active run；本设计暂算 active，阻止第二 run。
4. active-run 与 detail 的时序：detail 可能先返回旧消息，active-run 后到；前端如何避免闪烁。
5. 页面销毁时上传阶段丢失的附件是否需要服务端暂存（暂定不做，记录限制）。

## 4B. D3：PromptEnvelope、工具历史、压缩与缓存（v3）

### 4B.1 新增源码复核

- Codex 历史是 `ResponseItem` 序列，tool call/result 与普通消息同一历史；压缩 `compact.rs:745-859` 选择 retained items 后再放 summary；`compact_rs` 的 `ResponseItem` 不是纯文本。
- DSH `Session.deriveMessages()`（`session/index.ts:778-798`）按 surface 节点派生完整消息；compaction `region.ts:512-514` 用 user checkpoint + `surfaceOp replace`；`runtime-context.ts:76-92` 只在变化时 append user 快照。
- 我们 `agent_session_events.py:25` 的 `SURFACE_TYPES` 只有 `user/message`、`assistant/message`、`tool/result`；`assistant/tool_call` 不在 surface；`derive_surface` 的 `text = data.get("text") or data.get("summary")`，`tool/result` 的 data 只有 `result`，因此**跨轮历史实际丢掉了 tool call/result**。
- 我们 `agent_runtime_v2.py:632-643` 已经写了 `assistant/tool_call` 和 `tool/result` 事件，但投影层没有还原。
- 我们 `prune_tool_results`（`agent_context_budget.py:158-210`）会在每步/超限时改写 role=tool 的旧消息；这会改变已发送前缀的字节。

### 4B.2 D3 反驳

#### O20（Critical）跨轮 tool 历史丢失，compaction 的 pair 语义失效

现象：

- `assistant/tool_call` 不是 `SURFACE_TYPES`，不进入 history；
- `tool/result` 虽在 `SURFACE_TYPES`，但 `data` 没有 `text`，`derive_surface` 直接跳过；
- `derive_history` 只输出 user/assistant 文本。

后果：

- 下一轮模型看不到上一轮工具调用/结果；
- `select_compaction_range` 虽然考虑了 role=tool，但实际 history 里没有 tool，配对逻辑空转；
- Codex/DSH 的 tool evidence 连续性没有对齐。

修正 v3：

1. `SURFACE_TYPES` 增加 `assistant/tool_call`、`context/inject`；
2. 新增 `derive_messages_rich()`，按 OpenAI 消息形状还原：
   - `assistant/tool_call` → `{role:"assistant", content:"", tool_calls:[{id,name,arguments}]}`
   - `tool/result` → `{role:"tool", tool_call_id, content}`
   - `user/message` / `assistant/message` → 文本消息
3. `tool_call_id` 写入事件（当前事件没有 id）；旧事件无 id 时用 `seq` 生成稳定 id，保证回放一致；
4. `derive_history` 保留文本兼容，runtime 改用 rich derive；
5. compaction 基于 rich messages，tool pair 边界由 `tool_call_id` 保证。

#### O21（Critical）工具结果在每步被改写，前缀不稳定

`prune_tool_results` 对 role=tool 的消息做截断；在同一轮内新 tool result 被裁剪是必要的，但**旧消息被后续步骤再次裁剪**会改变已发前缀。

修正 v3：

- 工具结果在**首次落库/首次进入 messages 时**裁剪一次，保存 `content + spill_id`；
- 后续 step 不再改写已落库的 tool content；
- `prune_tool_results` 只用于“本轮新增、尚未落库”的结果，或 overflow 一次性重建；
- 落库事件带 `pruned=true/spill_id`，回放直接使用裁剪后的稳定文本。

#### O22（High）compaction summary 角色/位置错

当前 `derive_surface` 把 compact summary 当 **assistant**（`agent_session_events.py:170-177`），且 compact event 位于事件末尾。

修正 v3：

- summary 作为 **user checkpoint**，文本前缀 `【会话压缩 checkpoint】`；
- `session/compact` 记录 `shadowed_seqs`、`retained_seqs`、`checkpoint_id`；
- 投影时 summary 位于被替换区间的位置（不是 assistant 回复）；
- 原始事件保留，不物理删除。

#### O23（High）`limit=60` 滑窗

`agent_runtime_v2.py:242` + `agent_session_events.py:193`。

修正 v3：

- rich derive 全量返回；
- 不再 `surface[-limit:]`；
- 大小由 compaction 的 token 阈值控制；
- 仅在极端情况下保留“硬上限 + 先 compaction 再截断”的兜底，并记录 `truncated`。

#### O24（High）工具 schema 仍随消息变化

`_available_schemas` 按 `has_attachments`/`query_only`/`simple_chat` 改变 tools；tools 是请求前缀的一部分。

修正 v3：

- 会话 epoch 内 tools 固定：按用户权限过滤一次，包含附件工具；
- `query_only` 不再删 schema；通过 prompt/工具执行校验限制；
- `simple_chat` 不切换 system/tools；greeting 快速回复走不进入会话历史的旁路，或统一 prompt；
- `request/header` 记录 `tools_hash`，同会话变化即视为 epoch 变化（应避免）。

#### O25（High）system 仍有日期/动态块

`agent_runtime_prompt.py:20/56` 的 `{today}`；`agent_runtime_v2.py:289-324` 的 research/structured 拼接。

修正 v3：

- `STATIC_SYSTEM_PROMPT` 不含日期、项目、材料、检索结果；
- 日期/环境/资料/预填/附件块 → runtime snapshot；
- system 只保留稳定规则与工具使用规则；
- system hash 在一个会话内恒定（跨天也不变）。

#### O26（Medium）compaction 同步阻塞

`agent_runtime_context.py:32` 在 turn 前等待摘要模型。

修正 v3：

- Phase 1：只在 token 阈值触发；设置超时；失败走确定性 fallback；
- Phase 2：异步预压缩，按 `history_version` 采纳（Codex `AsyncCompactionState` 模式）；
- 不改变“压缩是一次前缀重建”的事实。

#### O27（Medium）token 估算口径

我们用 `chars_per_token=2.0` 估算；Codex 用 approx token，DSH 用 provider token meter。

修正 v3：

- 预算只作触发/保留估算，最终以 provider usage 校准；
- `cached_tokens` 按 step 记录；
- 压缩后记录 `token_before/token_after`（已有）；
- 测试用固定估算，不依赖真实 tokenizer。

### 4B.3 v3 PromptEnvelope（定稿候选）

```
messages = [
  {"role":"system","content": STATIC_SYSTEM_PROMPT},
  ...rich_history,                    # user/assistant/tool_call/tool_result
  {"role":"user","content": current_user_text},
  {"role":"user","content": runtime_snapshot_text}  # 仅变化时；DSH 顺序
]
tools = STABLE_TOOL_SCHEMAS            # 会话 epoch 内不变
```

说明：

- DSH 的 `agent.ts:444-458` 是先 append 本轮 decision messages，再 append runtime context；这里对齐该顺序；
- runtime snapshot 只在 `deepEqual` 变化时 append；
- 当前用户消息的附件块放在 current_user_text 内（只影响尾部）；
- 历史不重写；compaction 是唯一允许 replace 的操作。

### 4B.4 v3 compaction

```
surface = derive_surface(events)        # 全量，不 limit
if estimate_tokens(surface) >= threshold:
    range = select_compaction_range(messages, retain_tokens)
    summary = checkpoint_model(range) or fallback
    append session/compact:
       summary, shadowed_seqs, retained_seqs, checkpoint_id
    rebuild derive (generation)
```

- checkpoint 作为 **user** 消息；
- range 必须保持 assistant tool_call 与其 tool_result 配对；
- `retained_seqs` 保留尾部；
- compaction 后下一次请求前缀只变一次；之后 append-only；
- 不在每轮压缩，不在每轮截断。

### 4B.5 缓存验证

新增测试（设计约束）：

1. `prefix_hash(turn1) == prefix_hash(turn2)[:len(turn1)]`，在无 compaction 时；
2. 有附件/无附件、query/写入切换，`system_hash` 与 `tools_hash` 不变；
3. runtime snapshot 变化只追加尾部；
4. compaction 后 summary 为 user，且 `shadowed_seqs` 不丢原始事件；
5. tool_call/tool_result 回放 id 对齐；
6. `cached_tokens` 记录存在，采样窗口可查。

### 4B.6 D3 后的未决（进入 D4）

1. rich history 的事件字段/旧数据回放兼容；
2. tool result 首次裁剪的阈值/spill 语义；
3. `assistant/tool_call` 与 `assistant/message` 的合并规则；
4. compaction range 的精确边界（system 头、tool pair、保留尾部）；
5. runtime snapshot 用 `context/inject` 还是新事件类型；
6. system/tools hash 的规范化 JSON 口径；
7. 异步压缩 Phase 2 的 worker/版本校验；
8. D2 遗留的 stale/waiting/时序。

## 4C. D4：权限、幂等、安全与回滚（v4）

### 4C.1 新增源码复核

- 工具执行权限：`cloud-backend/app/services/agent_tools.py:3412 dispatch`，`:3417` 每次执行都检查 `spec.permission`；schema 过滤只是提前裁剪。
- turn 幂等收据：`cloud-backend/app/models/agent_draft.py:120 AgentTurnReceipt`，唯一键 `(user_id, conversation_id, client_turn_id, role)`；`agent_conversation_store.py:159-217` 用它做投影幂等。
- runtime 入口：`cloud-backend/app/routers/agent.py:3719-3773` 只预写 user projection、调用 `agent_runtime_v2.run`、写 assistant projection；**没有** `start_request/finish_request`，也没有 request_id 已终态回放。
- 请求 trace：`agent_runtime.py:355 start_request`、`:432 finish_request`（会写 `result_json`）、`:246 append_progress_event`（row 不存在时可用 progress 创建 trace）。
- DSH 的单写者/恢复：`session/index.ts:977`、`agent-loop/index.ts:808-812`；Codex 线程注册/恢复：`thread_manager.rs:1440`、`thread_processor.rs:4809`。
- 现有失败隔离：trace/progress 写入异常不会回滚业务（`agent_runtime.py:342-352`）。

### 4C.2 D4 反驳

#### O28（Critical）重复 request_id 仍会重跑 runtime

现象：

- `AgentTurnReceipt` 只保证“投影只写一次”；
- runtime 本身仍会重新调用模型、重新执行工具；
- 同一 request_id 重试可能重复写业务数据。

修正 v4：

1. `/agent/runtime/chat` 进入时先 `claim_run`：
   - 已存在同 user+request_id 且终态：返回 `result_json`，不重跑；
   - 已存在且 running：409 + `{request_id,status}`；
   - 不存在：创建/claim。
2. runtime 结束必须 `finish_request(result=完整 result)`，让 `result_json` 可回放。
3. `result_json` 缺失的旧 trace 视为不可回放，走 409/new id，不重跑旧 id。
4. Phase 1 明确：崩溃在工具执行后、终态前的重试仍可能重复副作用；不声称 exactly-once。需要后续 tool receipt（D5 决策是否本期）。

#### O29（Critical）runtime trace 没有终态 result

`agent_runtime_v2.run` 的 progress 会创建 trace（`agent_runtime.py:307-320`），但没有 `finish_request` 保存最终 `cards/actions/review_plan`。

修正 v4：

- `agent.py:3749` 成功后调用 `agent_runtime.finish_request(request_id, result=result, status=...)`；
- 失败/取消同样 finish；
- `trace_payload.result` 用于回放；
- 结果过大时截断并标 `truncated`（不丢关键 actions）。

#### O30（High）progress 可凭空创建 trace，伪造 active-run

`append_progress_event` 在 row 不存在时创建 trace，且只校验 user_id。

修正 v4：

- progress 创建 trace 前，若带 `conversation_id`，必须通过 `agent_scope.resolve_agent_scope` 校验项目归属；
- active-run 只接受 `endpoint='/api/agent/runtime/chat'` 或显式 `run_kind` 的 trace；
- 不把任意 progress trace 当运行中会话；
- `/agent/requests` 可保留全部 trace，但 active-run 过滤。

#### O31（High）稳定 tools superset 的权限面

v3 说“按权限过滤一次，附件工具始终可用”。需要区分：

- schema 只包含当前用户**有权限**的工具（避免暴露无权限工具描述）；
- 会话 epoch 内不因单条消息增删；
- 权限被撤销后 schema 可能过期，但 `dispatch` 二次检查仍拒绝执行；
- 若权限变化需要重建 epoch，必须记录 `tools_hash`，并接受一次前缀失效。

修正 v4：

```text
epoch_tools = TOOLS filtered by user permissions at conversation start
tools_hash = canonical_json(epoch_tools)
dispatch = permission check every call
```

不在每轮重新过滤；权限撤销由执行层兜底。

#### O32（High）cancel/stale 的授权边界

修正 v4：

- `POST cancel` 只允许 trace.user_id == current user，且 project 匹配；
- 不允许客户端触发 stale 清理；stale 只由查询/后台清理；
- active-run 只返回当前 user+project+conversation 的 trace；
- 锁 key 包含 user/project/conversation，避免跨用户 DoS。

#### O33（High）旧数据/旧事件兼容

- `assistant/tool_call` 旧事件没有 tool_call_id；
- `tool/result` 旧事件没有 text；
- `session/compact` 旧 summary 是 assistant。

修正 v4：

- rich derive 对旧事件回退：无 id 用 `seq` 生成；无 text 用 JSON `result` 序列化；旧 summary 仍按 assistant 读，但新 compaction 写 user；
- 不做 destructive migration；
- 读取层兼容两代数据。

#### O34（High）回滚与开关

修正 v4：

- 新增 env 开关：
  - `AGENT_RUN_RECOVERY`（active-run/cancel/detached）
  - `AGENT_PROMPT_ENVELOPE_V2`（static system + snapshot）
  - `AGENT_RICH_HISTORY`（tool call/result projection）
  - `AGENT_USER_CHECKPOINT`（compaction role）
- 默认关闭，灰度打开；关闭时走旧路径；
- 迁移先上，代码后上；回滚代码不回滚列/索引；
- rich history 切换可能影响模型行为，必须 A/B 回归。

#### O35（Medium）cancel 与 tool 执行中的边界

- 工具执行中不能强杀 DB 事务；
- cancel 只在 step 边界生效；
- 已执行的工具结果保留；
- 取消后不再 append assistant，但保留 `turn/end(reason=cancelled)`。

修正 v4：与 Codex `turn_suspension` 的“取消 task、保留 pending input”不同，我们不做 worker 恢复；只保证不继续下一 step。

#### O36（Medium）result_json 体积/敏感信息

- `result_json` 可能含 cards/actions/review_plan；
- active-run 不返回 result；只有显式 replay 返回；
- 上限 256KB，超限截断并标 `truncated`；
- trace 只对本人/本项目可见。

### 4C.3 v4 幂等状态机

```
claim_run(user, project, conversation, request_id):
  lock
  existing by request_id:
    running/waiting -> 409 attach
    completed -> replay result_json (if present)
    failed/cancelled -> 409; client must use new id
  active by conversation:
    other running -> 409
  create trace(running)
  unlock
```

- `request_id` 是幂等键；重试同 id 不重跑终态；
- 新请求必须新 id；
- 投影幂等仍由 `AgentTurnReceipt` 兜底；
- 工具副作用不承诺 exactly-once（见 O28）。

### 4C.4 安全/权限清单

- active-run：user + project + conversation 三重过滤；
- cancel：owner only；
- progress：conversation scope 校验；
- trace_payload：仅本人；
- tools schema：权限过滤一次 + dispatch 二次校验；
- lock：key 带 user/project/conversation；
- result replay：仅本人，大小上限。

### 4C.5 回滚/灰度

| 开关 | 默认 | 作用 | 回退 |
|---|---|---|---|
| `AGENT_RUN_RECOVERY` | off | active-run/cancel/detached | 关闭即回旧同步路径 |
| `AGENT_PROMPT_ENVELOPE_V2` | off | 静态 system + snapshot | 关闭回旧拼装 |
| `AGENT_RICH_HISTORY` | off | tool call/result 投影 | 关闭回旧 derive |
| `AGENT_USER_CHECKPOINT` | off | compact 用 user | 关闭回 assistant 旧读 |

迁移：

1. `cancel_requested` + 索引先上；
2. 代码双路径部署；
3. 灰度项目/用户；
4. 观察 `cached_tokens`、409/重试、stale；
5. 全量后删旧分支（下一期）。

### 4C.6 D4 后的未决（进入 D5 冻结）

1. tool receipt/exactly-once 是否本期；
2. result_json 256KB 上限与字段裁剪；
3. rich history 灰度范围；
4. `waiting` 是否 active-run；
5. stale TTL / heartbeat 频率；
6. 前端 detail/active-run 时序；
7. 测试矩阵与 DoD。

## 4D. D5：设计冻结（v5 / Freeze）

### 4D.1 冻结声明

本设计自本节起冻结。开发轮只能按本文件实现；若开发中发现源码/约束不一致，
必须先在该轮写“设计变更记录”，说明触发证据、影响、回退，再改代码。

冻结范围：

- 多会话 active run / claim / cancel / stale；
- 前端切会话/页面销毁恢复；
- PromptEnvelope / 稳定 tools / runtime snapshot；
- rich history / compaction checkpoint；
- 灰度开关、迁移、测试矩阵、开发切片。

明确不在本期：

- durable worker / 进程重启续跑；
- exactly-once 工具副作用；
- 跨副本 task 接管；
- 上传阶段客户端断网恢复；
- 自动异步压缩（Phase 2）。

### 4D.2 最终状态机

状态：

```
running -> waiting | completed | failed | cancelled
running --stale--> failed(error_stage=stale)
```

规则：

- `running`：模型/工具正在执行；active；
- `waiting`：已返回 ask_user/表单，等待用户输入；**非 active**，不阻塞下一条消息；
- `completed/failed/cancelled`：终态；
- `stale` 不新增状态，写 `failed + error_stage=stale`；
- `waiting` 的 trace 仍可查询，但 active-run 返回 `active=false`。

> D5 修正 D2 的“waiting 暂算 active”：本 runtime 在 ask_user 后本轮已结束，
> 没有后台 task，waiting 不应阻止下一条消息。

### 4D.3 最终 API

#### active-run

```
GET /agent/conversations/{conversation_id}/active-run
```

成功 200：

```json
{
  "active": true,
  "run": {
    "request_id": "req_...",
    "status": "running",
    "current_stage": "step_2",
    "started_at": "2026-12-08T11:00:00",
    "updated_at": "2026-12-08T11:00:05",
    "stale": false,
    "progress_events": [],
    "latest_progress_sequence": 0
  }
}
```

无 active：

```json
{"active": false, "run": null}
```

错误：

- 403：conversation 不属于当前 user/project；
- 404：conversation 不存在/无权限（不泄露存在性）。

#### cancel

```
POST /agent/requests/{request_id}/cancel
```

- 404：非本人/不存在；
- 200：`{"request_id": "...", "status": "cancelling|cancelled"}`；
- 只能本人；project 不匹配 403。

#### trace list

```
GET /agent/requests?conversation_id=...&limit=20
```

`trace_payload` 增加：

```json
{"conversation_id":"...", "stale":false}
```

#### runtime chat 幂等

`POST /agent/runtime/chat`：

- 无 `request_id`：服务端生成，不承诺幂等（兼容旧客户端）；
- 有 `request_id`：
  - 同 user 已 completed → 200 + 原 result + `replayed=true`；
  - running → 409 `{request_id,status}`；
  - waiting → 200 + 原 result（waiting 已结束本轮）或 409？**定：200 回放**；
  - failed/cancelled → 409，要求新 id；
  - 不同 user → 404（不泄露）。

### 4D.4 最终 DB 迁移

文件：`cloud-backend/migrations/2026-12-08_agent_run_state.sql`

```sql
ALTER TABLE agent_request_traces
  ADD COLUMN cancel_requested TINYINT(1) NOT NULL DEFAULT 0;

CREATE INDEX ix_agent_request_traces_conversation_status
  ON agent_request_traces
  (user_id, project_id, conversation_id, status, updated_at);
```

不新增表；不改旧列类型；不删数据。

模型同步：

- `AgentRequestTrace.cancel_requested: bool default False`；
- SQLite `create_all` 自动建；
- 旧库无列时，读写前迁移；代码不能假设列一定存在（启动检查/迁移步骤）。

### 4D.5 最终 PromptEnvelope

```
messages = [
  {"role":"system","content": STATIC_SYSTEM_PROMPT},
  ...rich_history,
  {"role":"user","content": current_user_text + attachment_block},
  {"role":"user","content": runtime_snapshot_text}   # 仅变化时
]
tools = STABLE_EPOCH_TOOLS
```

约束：

- `STATIC_SYSTEM_PROMPT`：无日期/项目/材料/检索/预填；
- `runtime_snapshot_text`：日期、环境、research、prefill、form_values；
- `runtime_snapshot_hash` 写入 `context/inject` 事件；相同 hash 不重复 append；
- `STABLE_EPOCH_TOOLS`：会话开始按权限过滤一次，附件工具包含；执行 `dispatch` 二次鉴权；
- 不用 `limit=60`；rich history 全量；
- 只有 compaction 允许 replace 历史。

### 4D.6 最终 compaction

触发：

```
estimate_messages_tokens(rich_history) >= threshold
or agent_session_events.needs_compact(...)
```

步骤：

1. 选范围：system 头之外，保留尾部 `retain_tokens`，tool_call/tool_result 不拆；
2. 摘要：checkpoint prompt；失败走确定性 fallback；
3. 写 `session/compact`：`summary`、`shadowed_seqs`、`retained_seqs`、`checkpoint_id`；
4. 投影：summary 作为 **user** checkpoint；原始事件保留；generation 重建；
5. 记录 `token_before/token_after`、model、usage；
6. Phase 1 同步 + 超时；Phase 2 异步不在本期。

### 4D.7 测试矩阵（冻结）

| ID | 层 | 断言 |
|---|---|---|
| T1 | backend | claim 同会话并发只成功一个 |
| T2 | backend | 同 request_id completed 回放，不重跑 |
| T3 | backend | running 409；waiting 回放；failed/cancelled 409 |
| T4 | backend | stale 标 failed(stale)，不永久 running |
| T5 | backend | active-run scope/404/403；waiting active=false |
| T6 | backend | cancel owner/project；取消后不 append assistant |
| T7 | backend | runtime 成功/失败都 finish_request(result) |
| T8 | backend | progress 建 trace 必须校验 conversation scope |
| T9 | backend | PromptEnvelope：system/tools hash 三轮不变 |
| T10 | backend | 附件/纯文本、query/write 切换 tools hash 不变 |
| T11 | backend | runtime snapshot 变化只追加尾部 |
| T12 | backend | rich history tool_call/tool_result 回放 id 对齐 |
| T13 | backend | compaction summary 为 user；原始事件保留；tool pair 不拆 |
| T14 | backend | `cached_tokens` 记录/采样可查 |
| T15 | frontend | detail+active-run 合并；切会话不丢 run |
| T16 | frontend | `sendRuntimeAttachments` 不提前 return |
| T17 | frontend | onShow 拉 active-run；onUnload 不 abort |
| T18 | frontend | stopGeneration 调 cancel API |
| T19 | manual | settings 页切换、redirectTo 销毁、重进、跨设备 |
| T20 | regression | core 33 + full isolated + front 全绿 |

### 4D.8 开发切片（冻结）

| 轮 | 切片 | 源码锚点 | 设计位置 | 验收 |
|---|---|---|---|---|
| I0 | 基线/开关/迁移骨架 | 现有 tests | §4D.4/§4D.9 | 记录基线，不改行为 |
| I1 | claim/lock/状态机 | Codex thread_manager:1440；DSH session:977；我们 agent_runtime:355 | §4D.2/4D.3 | T1-T4 |
| I2 | trace finish/replay/active-run/cancel | Codex thread_processor:4809；DSH agent-loop:763；我们 finish_request:432 | §4D.3/4D.4 | T2/T3/T5/T6/T7/T8 |
| I3 | 前端恢复 | DSH AgentLoop/agent.ts:314；我们 index:1033/1051/1829 | §4D.3 | T15-T18 |
| I4 | PromptEnvelope/稳定 tools | DSH runtime-context:76；Codex PromptCacheKey:345；我们 prompt:20/289 | §4D.5 | T9-T11 |
| I5 | rich history | DSH deriveMessages:778；我们 session_events:25/170 | §4D.5/4D.6 | T12 |
| I6 | compaction checkpoint | DSH region:512；Codex compact:745；我们 runtime_context:32 | §4D.6 | T13/T14 |
| I7 | 回归/灰度/DoD | 全部 | §4D.7/4D.9 | T19/T20 |

每轮必须写对齐表；若实现偏离设计，先改设计变更记录。

### 4D.9 灰度与回退

开关（默认 off）：

```
AGENT_RUN_RECOVERY
AGENT_PROMPT_ENVELOPE_V2
AGENT_RICH_HISTORY
AGENT_USER_CHECKPOINT
```

顺序：

1. 迁移；
2. 部署双路径；
3. 内部项目灰度；
4. 观察 409/重试/cached_tokens/stale；
5. 全量；
6. 回滚：关开关 → 回代码；列/索引保留。

### 4D.10 接受的风险（不再作为未决）

1. Phase 1 进程崩溃不续跑，只标 stale；
2. 工具副作用不保证 exactly-once；
3. 上传阶段页面销毁可能丢请求；
4. 跨副本只观察，不接管；
5. 权限撤销后 schema 可能短暂过期，执行层兜底；
6. 旧事件无 id/text 的兼容为 best-effort；
7. 真机 `redirectTo` 行为需 I3/T19 验证，若与假设不符，走设计变更。

### 4D.11 冻结签字

- 设计状态：**FROZEN**
- 未决 objection：0 个必须解决；接受风险见 §4D.10
- 开发入口：I0
- 变更规则：开发轮发现冲突 → 设计变更记录 → 更新本文件 → 再改代码

## 5. 设计冻结结论

D5 已完成冻结。后续不再新增设计范围；开发 Loop 从 I0 开始，每轮先对齐
源码锚点与本文件对应章节，再动代码。

## 6. 开发 Loop 规则（冻结后执行）

每轮必须：

```
源码锚点：Codex ... / DSH ... / 我们 ...
设计文档：§...
本轮切片：
不做：
验收：
回退：
```

结束必须：

- 定向测试 + core；
- 更新设计文档（若偏差）；
- 提交/推送；
- 失败回退，不带着红灯进入下一轮。

建议切片：

- I1 `AgentRun` 状态/锁/active-run API（后端）
- I2 前端 active-run 恢复 + 不再提前 return
- I3 PromptEnvelope 静态前缀 + runtime snapshot
- I4 工具 schema 稳定 + 去掉滑窗
- I5 compaction checkpoint 角色/位置
- I6 指标、回归、灰度、DoD

## 7. 决策记录

| ID | 决策 | 依据 | 状态 |
|---|---|---|---|
| D0-1 | 设计先冻结再开发 | 用户要求 | accepted |
| D0-2 | 复用 `AgentRequestTrace`，不先造新表 | 现有 conversation_id/status | provisional |
| D0-3 | Phase 1 只做 observe/reconnect，不承诺崩溃续跑 | O1 | accepted |
| D0-4 | system/tools 稳定，动态上下文尾部 append | Codex/DSH | accepted |
| D0-5 | compaction summary 用 user checkpoint | Codex/DSH | accepted |
| D0-6 | 禁止每轮 `limit=60` 滑窗 | DSH deriveMessages / Codex | accepted |
| D2-1 | 复用 `AgentRequestTrace`，不建 `agent_runs` 表 | 现有字段/索引 | accepted |
| D2-2 | 会话锁：Redis NX PX，MySQL GET_LOCK fallback，SQLite 进程锁 | agent_seq/agent_session_events 先例 | accepted |
| D2-3 | 锁只保护 check+create，trace 为事实源 | Codex/DSH 单写者 | accepted |
| D2-4 | stale TTL 900s，标 failed+error_stage=stale | O12 | accepted |
| D2-5 | 新增 `cancel_requested` 列 + conversation/status 索引 | O13/O16 | accepted |
| D2-6 | active-run API 返回最近100条 progress | O17 | accepted |
| D2-7 | 前端服务端优先，本地 progress 仅 fallback | O18 | accepted |
| D2-8 | Phase 1 只观察不接管跨副本 task | O19 | accepted |
| D3-1 | rich history 保留 tool_call/tool_result | O20 | accepted |
| D3-2 | 工具结果首次裁剪后落库，不再改写 | O21 | accepted |
| D3-3 | compact checkpoint 用 user 角色 | O22 | accepted |
| D3-4 | 全量 derive，取消 `limit=60` | O23 | accepted |
| D3-5 | 会话 epoch 内 tools 固定 | O24 | accepted |
| D3-6 | system 静态，动态上下文尾部 snapshot | O25 | accepted |
| D3-7 | Phase 1 同步预压缩，Phase 2 异步 | O26 | accepted |
| D4-1 | request_id 为整轮幂等键，终态回放 result_json | O28/O29 | accepted |
| D4-2 | active-run 只认 runtime chat trace，progress 建 trace 需 scope 校验 | O30 | accepted |
| D4-3 | tools 按权限过滤一次 + dispatch 二次校验 | O31 | accepted |
| D4-4 | cancel/stale 仅 owner/project 范围 | O32 | accepted |
| D4-5 | 旧事件读取兼容，不做破坏迁移 | O33 | accepted |
| D4-6 | 四个 env 开关灰度，默认关闭 | O34 | accepted |
| D4-7 | 取消只在 step 边界生效 | O35 | accepted |
| D4-8 | result_json 256KB 上限/截断标记 | O36 | accepted |
| D5-1 | `waiting` 非 active，不阻塞下一轮 | 本 runtime ask_user 后本轮结束 | accepted |
| D5-2 | 设计冻结，开发只按本文件实现 | 用户要求 | accepted |
| D5-3 | Phase 1 接受风险清单不阻塞开发 | §4D.10 | accepted |
| D5-4 | 开发切片 I0-I7，每轮先对齐源码/设计 | 用户要求 | accepted |

## 8. 状态账本

- 当前轮：D5（v5，FROZEN）
- 下一轮：I0（开发预检）
- 未决 objection：0 个必须解决；接受风险见 §4D.10
- 设计冻结：**FROZEN**
- 开发：未开始
