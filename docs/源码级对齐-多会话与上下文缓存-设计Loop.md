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

## 5. 未决问题（进入 D2）

1. 会话级锁落在 `AgentConversationMemory` 还是新 `AgentRun` 表？需要 D2 给出 schema/兼容方案。
2. 取消标志列名/迁移；MySQL expand-contract。
3. active-run API 返回 progress 上限/分页。
4. 前端 per-conversation 状态：只做“服务端优先 + 当前页”，还是引入 map？D2 决定。
5. 页面 `redirectTo` 销毁时，微信是否 abort 请求；需要真机验证。
6. Phase 1 是否值得做 detached task，还是仅 trace + 同步请求？D2 权衡。
7. compaction checkpoint 插入位置与 tool pair 平衡。
8. 缓存前缀 hash 的测试口径（序列化顺序、tools 顺序）。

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

## 8. 状态账本

- 当前轮：D0 + D1（v1）
- 下一轮：D2（锁/schema/前端生命周期）
- 未决 objection：见 §5
- 设计冻结：未完成
- 开发：未开始
