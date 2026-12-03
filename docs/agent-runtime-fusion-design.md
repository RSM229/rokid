| S4 | Codex `run_auto_compact()` `turn.rs:1155`；DSH `session/compact` replace | `needs_compact()` `agent_session_events.py:191`；`compact_session()` `:259`；runtime 超预算自动调用 `agent_runtime_v2.py:492` | 已按事件数/字符预算触发 | 长会话不会无限撞上下文 | 已采纳（step6） |

日期：2026-12-03
状态：阶段一设计稿（未进入阶段二实现）
范围：会话事件、附件、工具调用、循环终止、写入边界、流式、前端入口。

## 0. 源码来源与可复核性

| 项目 | 来源 | 版本 | 本机可复核路径 |
|---|---|---|---|
| Codex | `github.com/openai/codex` | `57f42a8113` | `C:/Users/NJHTR/IdeaProjects/codex` |
| DSH | `github.com/deepseek-ai/deepseek-harness` | `841f76d3` | `D:/xm/rokid/tmp/dsh-git`（阶段一临时 sparse checkout） |
| 我方 | 本仓库 | 当前工作区 | `cloud-backend/app/...` |

说明：`%TEMP%\dsh-git` 实际为空目录；阶段一使用官方 `master` 的 sparse checkout，HEAD `841f76d3`。所有 DSH 行号以该 checkout 为准，不是 README 推断。

说明二：`我方` 行号以当前 `HEAD` 基线为准；工作区未提交改动不参与复核。后端文件由核验脚本通过 `git show HEAD:...` 读取，避免脏工作区把行号带偏。

---

## 1. 逐函数差距表

列定义：
- **对方**：函数/类型 + `file:line`
- **我方**：对应实现 + `file:line`
- **差距**：缺失 / 逻辑不同 / 语义不同 / 位置不同
- **影响**：可观察行为
- **结论**：采纳 / 不采纳 / INCONCLUSIVE

### 1.1 循环与终止

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| L1 | Codex `run_turn()` `codex-rs/core/src/session/turn.rs:151`；外层 `loop` `:273` | `agent_runtime_v2.run()` `app/services/agent_runtime_v2.py:472`；`while True:` `:531` | 已实现状态循环：无 tool call / ask / final 才结束；固定步数语义终止已删除 | 长任务不再被 8 步截断；step 事件可回放 | 已采纳（step1） |
| L2 | DSH `ReactLoopAgent.kick/turn/step` `packages/core/agent-loop/src/agent.ts:270,314,422` | 同上 | 已有 turn/step 与 step 事件，但没有 kick/收件箱分层 | 工具调用可按 step 审计，kick 语义缺失 | 部分采纳（step1） |
| L3 | Codex 终止：无 tool call / token 超限 / 取消（`turn.rs:151` 注释、`:1155` compact） | `MAX_TOOL_CALLS=32` `agent_runtime_v2.py:27`、`MAX_WALL_SECONDS=300` `:28` | 步数/时长仅作安全兜底；语义终止由模型无工具调用、ask、final 决定 | 30 条日报不会被第 8 步切断 | 已采纳（step1） |
| L4 | DSH `turnEnds` + `next-step` 收件箱 + `result.concluded` `agent.ts:567-576`、`:409` | `_execute_calls()` `agent_runtime_v2.py:414`；`terminal` 判定含 `concluded/final` `:636`；`inbox/splice` `:520` | 已实现工具 concluded 终止与 next-step 收件箱 | 工具给出最终结果不再多调模型 | 已采纳（step4） |

### 1.2 工具 schema 与可见性

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| T1 | Codex `ToolRouter { registry, model_visible_specs }` `codex-rs/core/src/tools/router.rs:68`；`build_prompt` 注入 specs `turn.rs:1289` | `_available_schemas(user, step, has_attachments)` `agent_runtime_v2.py:138`；`openai_tool_schema()` `agent_tools.py:5021` | 已按 step 裁剪模型可见集合；registry 与可见集合仍未彻底分离 | 工具可见性可按步骤收敛，减少过早 proposal | 已采纳（step2） |
| T2 | DSH `ToolStep` 由 `agent/pre-step` 捕获，`tools.execute({toolStep})` `agent.ts:571` | 无 | 一次性把全部 V2 工具给模型 | 模型可能过早调 `proposal_*`，工具选择噪声大 | 采纳 DSH ToolStep |
| T3 | Codex `ToolSpec` 描述工具用途；`build_prompt` 只传 specs `turn.rs:1289` | 读取/顺序 guidance 已迁到 schema description（`agent_tools.py:4740` read_table、`:4747` view_image）；system prompt 仅保留领域规则 `agent_runtime_v2.py:42` | guidance 不再由 system prompt 承担 | 工具改名/增删不再牵动提示词 | 已采纳（step3） |
| T4 | DSH `contracts.ts:33-35` 明确“新增工具不鼓励加 guidance，把模型需要的信息放进 description/参数描述” | 同上 | 已一致：工具 description 承担 guidance | 与 DSH 设计原则一致 | 已采纳（step3） |

### 1.3 工具解析、校验、错误

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| E1 | Codex `ToolRouter::build_tool_call()` 解析 `FunctionCall/CustomToolCall/ToolSearchCall` `router.rs:154` | 网关 `stream_chat_completion()` 归一 OpenAI function 增量 `model_gateway.py:368`；runtime 仍只解析 `function` `agent_runtime_v2.py:531` | OpenAI function 流式已归一；custom/tool_search 仍无 | 供应商返回自定义工具形态时接不住 | 部分采纳（step5） |
| E2 | DSH `createSuccessResult()` 校验 `tool.output.schema` `pipeline.ts:625-627` | `ToolSpec.output_schema` `agent_tools.py:147`；`_validate_output()` `agent_runtime_v2.py:331`；失败回灌 `INVALID_TOOL_OUTPUT` | 工具输出已按 schema 校验 | 畸形输出不会进历史 | 已采纳（step3） |
| E3 | Codex `FunctionCallError::RespondToModel` 回灌 `stream_events_utils.rs:362` | `_execute_tool()` 统一返回 `_error(code, retryable)` `agent_runtime_v2.py:331`；`_error()` `:190` | 错误已带 code/retryable | 模型可区分参数错/权限错/暂时不可用 | 部分采纳（step4） |
| E4 | DSH 未知工具 `UNKNOWN_TOOL` `pipeline.ts:21` | `_execute_tool()` 对 V2_TOOLS 之外的调用返回 `UNKNOWN_TOOL` `agent_runtime_v2.py:331` | 未知工具已是显式错误 | 模型不会把未知工具当成功 | 已采纳（step4） |

### 1.4 执行策略：并行、审批、取消、恢复

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| X1 | Codex `supports_parallel` + 读写锁 `parallel.rs:113,153` | `_execute_calls()` 读工具并行、写工具独占 `agent_runtime_v2.py:414` | 已实现读并行/写独占 | 多附件/多 sheet 读取变快 | 已采纳（step4） |
| X2 | DSH `executionMode()` fail-closed `pipeline.ts:169-173` | 无并发元数据 | 没有 `isConcurrencySafe` | 无法安全并行 | 采纳 DSH |
| X3 | Codex `AskForApproval` 策略 `tools/handlers/mod.rs:215`；DSH `tools/pre-execute` + `serviceAsk` `pipeline.ts:271-275` | proposal 是唯一写入门；没有 allow/ask 策略抽象 | 所有写都走 proposal，缺少按工具/权限分级 | 简单低风险写入也要确认；高风险写入没有策略层 | 采纳审批策略，proposal 作为 ask 结果 |
| X4 | Codex `CancellationToken`；DSH `ToolCallRecovery` 补记结果（agent.ts 恢复段） | `_execute_calls` 单条读异常恢复为 tool/result `agent_runtime_v2.py:435`；取消补 `turn/end(cancelled)` `:680` | 取消可回放；并行读失败不丢其它结果 | 重试不再整轮失败 | 已采纳（step4） |
| X5 | Codex `FunctionCallError::Fatal` 终止；其他回灌 `parallel.rs:73` | `_error(..., fatal=True)` `agent_runtime_v2.py:190`；fatal 结果写 `error/fatal_tool` 并 `_finish` `:655` | 致命/可恢复已分类 | 致命工具错误终止，普通错误回灌模型 | 已采纳（step4） |

### 1.5 系统提示、会话、压缩

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| S1 | Codex `build_prompt(base_instructions + tools + input)` `turn.rs:1289` | `_SYSTEM_TEMPLATE` 仍拼规则 + `history` 消息 `agent_runtime_v2.py:42,472` | prompt 仍未拆成可组合段 | 提示词不可按 step 组合 | 采纳 Codex 组装（待 step6） |
| S2 | DSH `SessionEvent` append-only、`surfaceOp`、`sourceEventSeqs` `session/types.ts:302,462,491` | `AgentSessionEvent` `agent_session_event.py:11`；`derive_messages()` `agent_session_events.py:181`；runtime 取派生历史 `agent_runtime_v2.py:505`；compact 用 `session/compact` 遮蔽 | 事件已是模型历史真源；replace 以 shadowed_seqs 实现 | 旧 surface 被遮蔽但原始事件保留，可回放 | 已采纳（step6） |
| S3 | DSH `system-prompt` 每次 `assemble()` 捕获 tool schema/版本 `system-prompt/README.zh.md` | 无 `request/header` 快照 | 无法复现“这一轮模型看到了哪些工具/提示” | 回归无法定位 | 采纳 request/header |
| S4 | Codex `run_auto_compact()` `turn.rs:1155`；DSH `session/compact` replace | `compact_session()` `agent_session_events.py:224`；runtime 仍未自动调用 | 无预算触发 | 长会话会撞上下文 | 采纳自动 compact（待 step6） |

### 1.6 附件与多模态

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| A1 | DSH 通用文件原样保存、只给句柄/只读路径 `attachment/README.zh.md:40,107` | `store_attachment()` + `handle_text()` `agent_attachment_service.py:35,109` | 方向一致；我方有类型白名单/25MB 上限 | 超出白名单/大文件被拒 | 采纳句柄模型；白名单/上限作为部署策略保留（非语义解析） |
| A2 | DSH 图片规范化后作为 image block；通用文件字节不进模型 `README.zh.md:12` | `view_image()` 走水印 OCR + `observe_image()` `agent_attachment_service.py:197` | 我方没有把原图作为 image block 发给模型，只给 OCR/观察文本 | 模型看不到原图，细节丢失 | 采纳 image block；OCR/观察作为工具结果并存 |
| A3 | Codex `for_prompt()` 按模型模态裁剪图片/音频 `context_manager/history.rs:145` | 无模态裁剪；`view_image` 总是 OCR+vision | 模型不支持 vision 时仍走 vision | 失败/浪费 | 采纳模态裁剪 |

### 1.7 前端与旧路径

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| F1 | 两家只有一套 agent loop | 附件走 `/agent/runtime/chat`；runtime SSE 入口 `agent.py:3676`；前端小助手已接 runtime 开关 `ssistantRuntimeV2`（默认关，旧流回退） | 双 runtime 代码都在，默认仍走旧流 | 默认行为未变，可灰度验证 | 部分采纳（step8） |
| F2 | 两家模型直接选工具 | 旧 `/agent/chat` 有 `_hazard_intent`、`_RECORD_HINTS`、`_TASK_HINTS` | 关键词意图分类仍在旧路径 | “记录巡视工作”类问题会复现 | 采纳移除旧意图路由（兼容期只读） |

---

## 2. 采纳的设计决策

### D1. 用状态驱动循环替代固定步数

> 阶段二 step1/step4/step5：状态循环、`concluded`/`inbox`、网关流式 tool_call 归一、runtime 流式适配已落地。

来源：
- Codex `codex-rs/core/src/session/turn.rs:151`（模型只回 function calls 或 assistant message）
- DSH `packages/core/agent-loop/src/agent.ts:567-576`（toolCalls / tools.execute / next-step）

设计：

```
turn:
  while true:
    decision = pre_step()          # 读 inbox、草稿、toolStep
    if reject: turn/end(blocked); return
    step/start
    message = llm.stream(messages, visible_tools(decision.toolStep))
    if no tool_calls: turn/end(completed); break
    results = tools.execute(calls, parallel=is_safe)
    append tool/result
    inbox.splice(next-step, results.contexts)
    if results.concluded: turn/end(completed); break
    step/end
```

删除 `MAX_STEPS=8` 作为语义终止；只保留 `max_tool_calls` / `max_wall_time` / 重复调用 hash 检测。

### D2. 工具可见性按 step 暴露

来源：
- Codex `router.rs:68`（registry 与 model_visible_specs 分离）
- DSH `agent.ts:571`（`toolStep` 传给 tools.execute）

设计：

- step 0：`attachment_describe/session_search/attachment_search/ask_user/final`
- 读到附件后：`attachment_read_text/read_table/view_image`
- 形成候选后：`proposal_create_work_records`
- 用户明确要求隐患：`proposal_create_hazard`

实现为 `pre_step() -> visible_tool_names`，schema 只返回该集合。

### D3. 工具指导归工具 schema，不进 system prompt

> 阶段二 step3：读取/顺序 guidance 已迁到工具 description；system prompt 只保留领域规则。

来源：
- Codex `turn.rs:1289`（只把 ToolSpec 放进 Prompt）
- DSH `contracts.ts:33-35,101-106`（guidance 不鼓励新增；description/参数描述承担）

设计：

- `attachment_read_table.desc` 写“原始单元格、不要假设表头/一行一条”；
- `attachment_view_image.desc` 写“只在用户要求看图片/判断现场时调用”；
- `proposal_create_work_records.desc` 写“读完材料、形成候选后调用，一条或多条”；
- system prompt 只保留身份、来源层级、写入边界、prompt injection 防护。

### D4. 工具执行：并行/独占、审批、错误、恢复

> 阶段二 step4：concluded/inbox、读并行/写独占、错误 envelope、Fatal 分类、取消/并行读恢复已落地。

来源：
- Codex `parallel.rs:73,113`；`handlers/mod.rs:215`
- DSH `pipeline.ts:169-173,271-275`

设计：

- 工具元数据：`concurrency_safe`（读 true，写 false）；
- 执行器按 `concurrency_safe` 读锁/写锁；
- 统一结果：`{ok, data, error:{code,message,retryable}, source_refs}`；
- 未知工具/参数错/权限错/暂时不可用分别编码；
- 取消时已启动工具结果写 `tool/result`，不丢；
- 写入工具只返回 proposal，审批由 `proposal.confirm` 完成。

### D5. 输出 schema 校验

> 阶段二 step3：`ToolSpec.output_schema` + `_validate_output()` 已落地，失败回灌 `INVALID_TOOL_OUTPUT`。

来源：
- DSH `pipeline.ts:625-627`（`validateJsonSchemaValue(tool.output.schema, ...)`）

设计：

- 每个工具声明 `output_schema`；
- 成功结果先校验再进历史；
- 校验失败 → `INVALID_TOOL_OUTPUT` 回灌模型，不写库。

### D6. 会话事件是模型历史真源

> 阶段二 step6：`derive_messages()` 成为历史源；`needs_compact()`/`compact_session()` 在 runtime 超预算时自动触发，遮蔽旧 surface、保留原始事件。

来源：
- DSH `session/types.ts:302,462,491`（SessionEvent / surfaceOp / sourceEventSeqs）
- Codex `context_manager/history.rs:145`（`for_prompt` 是投影，不是另一份历史）

设计：

- `derive_messages(events)` 生成模型消息；
- `user/message`、`assistant/message`、`tool/result` 带 `surfaceOp`；
- compact 用 `replace` 遮蔽旧 surface，原始事件保留；
- `request/header` 记录本轮 model/tools/system 快照。

### D7. 附件句柄 + 图片模态

来源：
- DSH `attachment/README.zh.md:40,107`（通用文件只给句柄/路径）
- Codex `history.rs:145`（按模态投影图片）

设计：

- 文件：不可变字节 + handle，模型用 `attachment_read_*` 按需读；
- 图片：规范化后作为 image block 发给支持 vision 的模型；同时提供 `attachment_view_image` 返回 OCR/观察；
- 不支持 vision 的模型：`for_prompt` 裁剪 image block，只留文本句柄/观察。

### D8. 纯文本与附件统一入口

> 阶段二 step7b：runtime SSE 入口 `/agent/runtime/chat/stream` 已提供并落历史；前端切换（step8）后旧 `/agent/chat/stream` 仅作回退。 阶段二 step8：小助手已接 runtime 开关，默认关。

来源：
- Codex `turn.rs:151`（所有输入进入同一 turn loop）
- DSH `agent.ts:314`（同一 turn 处理所有输入）

设计：

- 前端只有一个发送入口，附件先上传句柄；
- 纯文本也进 `/agent/runtime/chat`；
- 旧 `/agent/chat` 保留只读兼容，不再扩展关键词路由。

---

## 3. 不采纳 / 暂不采纳

| 项 | 原因 |
|---|---|
| DSH 无文件类型白名单、无大小上限 | 生产安全需要上限；保留 25MB/类型白名单作为部署策略，但不做业务解析 |
| DSH 无 `maxSteps` | 采纳其状态终止，但仍保留安全上限，防止模型死循环 |
| Codex 全量 shell/apply_patch 工具 | 工作台不需要通用 shell；只保留业务读取/提案工具 |
| Codex 完整 multi-agent/fork | 当前单会话单 agent，未到需要；标 INCONCLUSIVE 后续评估 |

---

## 4. 阶段二实现顺序（依赖顺序）

1. 循环与终止：`agent_runtime_v2.py` 状态机、`step/start/end`、删除语义 `MAX_STEPS`
2. 工具可见性：`pre_step() -> visible_tool_names`、schema 过滤
3. 工具定义：`concurrency_safe`、`output_schema`、description 承担 guidance
4. 执行管道：并行/独占、错误 envelope、取消、恢复
5. 网关：流式 `tool_call` delta
6. 会话 surface：`derive_messages`、`request/header`
7. 纯文本切 runtime，旧 `/agent/chat` 只读兼容
8. 前端删除 `sendAttachmentsLegacy`，统一入口

每一步必须：实现 → 单测 → 破坏验证 → 构建检查 → `.loop/log` → `state.json` → 提交。

### 4.1 阶段二实施状态（持续更新）

| 步骤 | 状态 | 提交 | 证据 |
|---|---|---|---|
| 1 循环与终止 | 已完成 | 0ef17f5 | `while True` + `step/start/end` + 安全上限；单测通过 |
| 2 工具可见性 | 已完成 | 0ef17f5 | `_available_schemas(step, has_attachments)`；单测 `test_tool_visibility_is_step_scoped` |
| 3 工具定义 | 已完成 | d50c1a9 | `ToolSpec.concurrency_safe/output_schema` + `_validate_output`；guidance 迁到 description；新增 3 个单测 |
| 4 执行管道 | 已完成 | 68e32ed | concluded/inbox、读并行/写独占、错误 envelope、Fatal 分类、取消/并行读恢复已落地；15 单测通过 |
| 5 流式 tool_call | 已完成 | 370abfc | `_merge_tool_call_piece`/`_flush_tool_calls` + 结束兜底 flush；3 单测通过；runtime 接入留待 step7 |
| 6 会话 surface | 已完成 | ea136e7 | `derive_messages` + 自动 compact（80 事件/12000 字符）+ request/header；17 单测通过 |
| 7 纯文本统一入口 | 已完成 | a6532b1 | `/agent/runtime/chat/stream` SSE + 历史落库；旧 `/agent/chat/stream` 保留回退；前端切换留 step8 |
| 8 前端统一入口 | 部分 | f7561ac | 小助手 runtime SSE 开关（`localStorage.assistantRuntimeV2=1`）已接，默认关；生产后端未部署 runtime SSE，开启需灰度 |


---

## 5. 核验脚本契约

脚本：`scripts/verify_runtime_fusion.cjs`

检查：

1. 本文存在，且包含“逐函数差距表”“采纳的设计决策”“INCONCLUSIVE”；
2. 差距表每行有“来源/我方/差距/影响/结论”；
3. 每个“来源：path:line”可解析：Codex 相对仓库路径存在且行号不越界；DSH 路径基于 `D:/xm/rokid/tmp/dsh-git` 存在且行号不越界；
4. 不允许模糊措辞；
5. 所有 `INCONCLUSIVE` 行必须说明原因。

---

## 6. INCONCLUSIVE

- DSH 的本地 checkout 是阶段一临时 sparse checkout，不是用户最初说的 `%TEMP%\dsh-git`；行号以 `841f76d3` 为准，换版本需重跑脚本。
- Codex 的审批 handler 全部分支未逐行读完；本稿只引用 `AskForApproval` 与 `tools/handlers/mod.rs` 关键段，未读部分不作为采纳依据。
- 各供应商对 OpenAI `tools` / `tool_calls` 的兼容性未做全矩阵实测；流式 tool_call delta 的供应商差异标 INCONCLUSIVE，阶段二先做兼容层再实测。

---

## 7. 持续开发 loop 协议

- 每步闭环：读文档与代码 → 最小实现 → 单测 → 破坏验证 → 构建检查 → 同步更新本文（差距表行号/§4.1 状态）→ 写 `.loop/log` 与 `.loop/state.json` → 提交并推送。
- 文档引用以 `HEAD` 基线为准，提交前必须通过 `node scripts/verify_runtime_fusion.cjs`。
- 任一步被生产约束阻塞时，在 §4.1 标记 blocked 并写明原因，不跳过继续下一步。
