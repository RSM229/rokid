# 工作台 Agent 运行时：Codex / DSH 融合设计（阶段一）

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
| L1 | Codex `run_turn()` `codex-rs/core/src/session/turn.rs:151`；外层 `loop` `:273` | `agent_runtime_v2.run()` `app/services/agent_runtime_v2.py:351` | 我方是单函数 `for _step in range(MAX_STEPS)`；没有显式 `turn/step` 状态机 | 长任务被 8 步截断；无法按 step 回放 | 采纳 Codex/DSH 状态驱动 |
| L2 | DSH `ReactLoopAgent.kick/turn/step` `packages/core/agent-loop/src/agent.ts:270,314,422` | 同上 | 我方没有 `kick → turn → step` 分层，也没有 `step/start/end` 事件 | 工具调用与模型请求无法按 step 审计 | 采纳 DSH 三层结构 |
| L3 | Codex 终止：无 tool call / token 超限 / 取消（`turn.rs:151` 注释、`:1155` compact） | `MAX_STEPS = 8` `agent_runtime_v2.py:22`、`:407` | 语义终止被硬编码步数替代 | 复杂的 30 条日报可能在第 8 步被切断 | 采纳状态终止 + 安全上限 |
| L4 | DSH `turnEnds` + `next-step` 收件箱 + `result.concluded` `agent.ts:567-576`、`:409` | `_execute_tool()` 后直接 `continue` `agent_runtime_v2.py:322,407` | 没有“工具宣布 concluded”与收件箱状态 | 工具已给出最终结果仍继续调模型，浪费/漂移 | 采纳 DSH concluded/inbox |

### 1.2 工具 schema 与可见性

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| T1 | Codex `ToolRouter { registry, model_visible_specs }` `codex-rs/core/src/tools/router.rs:68`；`build_prompt` 注入 specs `turn.rs:1289` | `_available_schemas()` `agent_runtime_v2.py:115`；`openai_tool_schema()` `agent_tools.py:4991` | 我方有 schema，但没有“注册表 handler”和“模型可见集合”分离 | 工具可见性与可执行性耦合，难以按权限/步骤裁剪 | 采纳 Codex 分离 |
| T2 | DSH `ToolStep` 由 `agent/pre-step` 捕获，`tools.execute({toolStep})` `agent.ts:571` | 无 | 一次性把全部 V2 工具给模型 | 模型可能过早调 `proposal_*`，工具选择噪声大 | 采纳 DSH ToolStep |
| T3 | Codex `ToolSpec` 描述工具用途；`build_prompt` 只传 specs `turn.rs:1289` | `_SYSTEM_TEMPLATE` 里写死“先 attachment_describe…再 read_text/read_table/view_image” `agent_runtime_v2.py:33-44` | 工具指导写在 system prompt，不在工具 schema | 工具改名/增删时提示词漂移；模型看不到 per-tool 说明 | 采纳 Codex/DSH：指导归工具 |
| T4 | DSH `contracts.ts:33-35` 明确“新增工具不鼓励加 guidance，把模型需要的信息放进 description/参数描述” | 同上 | 我方反向：system prompt 承担工具指导 | 与 DSH 设计原则冲突 | 采纳 DSH |

### 1.3 工具解析、校验、错误

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| E1 | Codex `ToolRouter::build_tool_call()` 解析 `FunctionCall/CustomToolCall/ToolSearchCall` `router.rs:154` | 网关 `chat_completion_message()` 返回 `tool_calls`，runtime 自行解析 `agent_runtime_v2.py:407` | 我方只解析 OpenAI `function`，没有 custom/tool_search 分支 | 供应商/工具形态变化时接不住 | 采纳 Codex 解析分层 |
| E2 | DSH `createSuccessResult()` 校验 `tool.output.schema` `pipeline.ts:625-627` | 无统一 output schema；handler 直接返回 dict | 工具输出无结构校验 | 模型可能拿到畸形数据继续推理 | 采纳 DSH output schema |
| E3 | Codex `FunctionCallError::RespondToModel` 回灌 `stream_events_utils.rs:362` | `_execute_tool()` 返回 `{ok:false}`，runtime 作为 tool 消息回灌 `agent_runtime_v2.py:322` | 错误结构不统一（无 code/retryable） | 模型无法区分“参数错/权限错/暂时不可用” | 采纳 DSH/Codex 错误 envelope |
| E4 | DSH 未知工具 `UNKNOWN_TOOL` `pipeline.ts:21` | `agent_tools.dispatch()` 未知工具返回 `_ok("不确定要执行哪个操作")` `agent_tools.py:4977` | 未知工具被当成成功文本 | 模型可能误以为工具执行成功 | 采纳显式错误 |

### 1.4 执行策略：并行、审批、取消、恢复

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| X1 | Codex `supports_parallel` + 读写锁 `parallel.rs:113,153` | `_execute_tool()` 顺序执行 `agent_runtime_v2.py:322` | 读工具不并行 | 多附件/多 sheet 读取慢 | 采纳并行分类 |
| X2 | DSH `executionMode()` fail-closed `pipeline.ts:169-173` | 无并发元数据 | 没有 `isConcurrencySafe` | 无法安全并行 | 采纳 DSH |
| X3 | Codex `AskForApproval` 策略 `tools/handlers/mod.rs:215`；DSH `tools/pre-execute` + `serviceAsk` `pipeline.ts:271-275` | proposal 是唯一写入门；没有 allow/ask 策略抽象 | 所有写都走 proposal，缺少按工具/权限分级 | 简单低风险写入也要确认；高风险写入没有策略层 | 采纳审批策略，proposal 作为 ask 结果 |
| X4 | Codex `CancellationToken`；DSH `ToolCallRecovery` 补记结果（agent.ts 恢复段） | 无取消；异常直接 `_finish` | 取消/中途失败可能丢未提交工具结果 | 回放缺失、用户重试重复执行 | 采纳取消 + 恢复 |
| X5 | Codex `FunctionCallError::Fatal` 终止；其他回灌 `parallel.rs:73` | 所有异常统一 `_finish` 文本 | 致命/可恢复未分类 | 该终止的继续、该继续的终止 | 采纳错误分类 |

### 1.5 系统提示、会话、压缩

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| S1 | Codex `build_prompt(base_instructions + tools + input)` `turn.rs:1289` | `_SYSTEM_TEMPLATE` 一大段规则 + `user_content` 拼 session block `agent_runtime_v2.py:33,351` | 我方把状态/规则/上下文混在 prompt 字符串 | 提示词不可组合、不可按 step 变化 | 采纳 Codex 组装 |
| S2 | DSH `SessionEvent` append-only、`surfaceOp`、`sourceEventSeqs` `session/types.ts:302,462,491` | `AgentSessionEvent` 有字段 `agent_session_event.py:11`，但 runtime 用 `render_context_block()` `:169` 拼字符串 | 事件是审计日志，不是模型历史真源 | surface/compact 语义没有真正进入模型上下文 | 采纳 DSH deriveMessages |
| S3 | DSH `system-prompt` 每次 `assemble()` 捕获 tool schema/版本 `system-prompt/README.zh.md` | 无 `request/header` 快照 | 无法复现“这一轮模型看到了哪些工具/提示” | 回归无法定位 | 采纳 request/header |
| S4 | Codex `run_auto_compact()` `turn.rs:1155`；DSH `session/compact` replace | `compact_session()` 存在 `agent_session_events.py:212`，但 runtime 从不自动调用 | 没有预算触发 | 长会话会撞上下文 | 采纳自动 compact |

### 1.6 附件与多模态

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| A1 | DSH 通用文件原样保存、只给句柄/只读路径 `attachment/README.zh.md:40,107` | `store_attachment()` + `handle_text()` `agent_attachment_service.py:35,109` | 方向一致；我方有类型白名单/25MB 上限 | 超出白名单/大文件被拒 | 采纳句柄模型；白名单/上限作为部署策略保留（非语义解析） |
| A2 | DSH 图片规范化后作为 image block；通用文件字节不进模型 `README.zh.md:12` | `view_image()` 走水印 OCR + `observe_image()` `agent_attachment_service.py:197` | 我方没有把原图作为 image block 发给模型，只给 OCR/观察文本 | 模型看不到原图，细节丢失 | 采纳 image block；OCR/观察作为工具结果并存 |
| A3 | Codex `for_prompt()` 按模型模态裁剪图片/音频 `context_manager/history.rs:145` | 无模态裁剪；`view_image` 总是 OCR+vision | 模型不支持 vision 时仍走 vision | 失败/浪费 | 采纳模态裁剪 |

### 1.7 前端与旧路径

| # | 对方 | 我方 | 差距 | 影响 | 结论 |
|---|---|---|---|---|---|
| F1 | 两家只有一套 agent loop | 附件走 `/agent/runtime/chat`；纯文本仍走 `/agent/chat`；`sendAttachmentsLegacy` 仍在 | 双 runtime 双协议 | 文本/附件行为不一致，旧关键词路由仍在 | 采纳统一入口 |
| F2 | 两家模型直接选工具 | 旧 `/agent/chat` 有 `_hazard_intent`、`_RECORD_HINTS`、`_TASK_HINTS` | 关键词意图分类仍在旧路径 | “记录巡视工作”类问题会复现 | 采纳移除旧意图路由（兼容期只读） |

---

## 2. 采纳的设计决策

### D1. 用状态驱动循环替代固定步数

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

来源：
- Codex `turn.rs:1289`（只把 ToolSpec 放进 Prompt）
- DSH `contracts.ts:33-35,101-106`（guidance 不鼓励新增；description/参数描述承担）

设计：

- `attachment_read_table.desc` 写“原始单元格、不要假设表头/一行一条”；
- `attachment_view_image.desc` 写“只在用户要求看图片/判断现场时调用”；
- `proposal_create_work_records.desc` 写“读完材料、形成候选后调用，一条或多条”；
- system prompt 只保留身份、来源层级、写入边界、prompt injection 防护。

### D4. 工具执行：并行/独占、审批、错误、恢复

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

来源：
- DSH `pipeline.ts:625-627`（`validateJsonSchemaValue(tool.output.schema, ...)`）

设计：

- 每个工具声明 `output_schema`；
- 成功结果先校验再进历史；
- 校验失败 → `INVALID_TOOL_OUTPUT` 回灌模型，不写库。

### D6. 会话事件是模型历史真源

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
