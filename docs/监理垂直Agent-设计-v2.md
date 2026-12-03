# 监理垂直 Agent 设计（v2）

日期：2026-12-03
状态：设计稿 v2（含 v1 自我反驳记录；未开始按此重构）
目标：替代“按文件类型/按步骤写死”的流程，支持图片、表格、PDF、文本任意 N:N:N:N 组合，由模型自主选择工具并产出可审核的工作记录/隐患候选。

---

## 0. 证据基线（可复核）

### 0.1 我方现状

| 证据 | 位置 | 说明 |
|---|---|---|
| 工具循环 | `cloud-backend/app/services/agent_runtime_v2.py:508` `run()` | `while True` + step/turn 事件，已不是固定 8 步 |
| 工具可见性 | 同文件 `:136` `_available_schemas()` | **仍是按 step 写死**：`names = READ_CONCURRENCY | ask/final`；`if (not has_attachments) or step >= 1: names |= PROPOSAL_TOOLS` |
| 附件工具 | `cloud-backend/app/services/agent_tools.py` | `attachment_describe/read_text/read_table/view_image/search` |
| 提案工具 | 同文件 | `proposal_create_work_records`、`proposal_create_hazard` |
| 旧路径关键词 | `cloud-backend/app/routers/agent.py` | `_hazard_intent`、`_EXISTING_RECORD_HINTS` 等，旧 `/agent/chat` 仍有 |
| 小程序旧附件管线 | `wechat-miniprogram/miniprogram/pages/agent/index.ts` | legacy 里按 `kind` 拆图片/文件，图片先 OCR/观察，文件先解析，默认“记录今天的工作” |
| 小程序句柄链路 | 同文件 | 上传句柄 + `/agent/chat` `attachment_ids`；生产已验证能读图，但仍是旧后端单步 |
| 生产 runtime | `https://www.baize.gdces.cn/api/agent/runtime/chat` | 实测 404；生产实际走旧 `/agent/chat` |

### 0.2 参考源码

| 参考 | 位置 | 采用点 |
|---|---|---|
| DSH 工具契约 | `tmp/dsh-git/packages/core/tools/src/contracts.ts` | `ToolDefinition` 强制 `output.schema`；新增工具不鼓励加 guidance，信息放 description/参数描述（`:33`、`:56`） |
| DSH 工具执行 | `tmp/dsh-git/packages/core/tools/src/pipeline.ts` | `executionMode()` fail-closed（`:169-173`）；输出 schema 校验（`:627`）；未知工具 `UNKNOWN_TOOL`（`:21`） |
| DSH 循环 | `tmp/dsh-git/packages/core/agent-loop/src/agent.ts` | `kick/turn/step`（`:270,314,422`）；`ToolStep.capture`（`:294`）；`tools.execute`（`:571`）；`additionalContexts` splice 到 next-step（`:576`）；`result.concluded` 终止（`:578`） |
| DSH 会话 | `tmp/dsh-git/packages/core/session` | append-only、surfaceOp、request/header 快照 |
| Codex 工具路由 | `C:/Users/NJHTR/IdeaProjects/codex/codex-rs/core/src/tools/router.rs` | `ToolRouter { registry, model_visible_specs }` 分离 |
| Codex 并行 | `codex-rs/core/src/tools/parallel.rs` | `supports_parallel` + 读写锁 |
| Codex 历史投影 | `codex-rs/core/src/context_manager/history.rs:145` | `for_prompt()` 是投影，按模态裁剪 |
| Codex 压缩 | `codex-rs/core/src/session/turn.rs:436` 附近 | 自动 compact |
| MCP 能力面 | `codex-rs/app-server/src/request_processors/mcp_processor.rs`、`app-server/tests/suite/v2/mcp_tool.rs` | 工具调用、elicitation、server refresh；MCP 把能力发现/调用标准化 |
| Skills | 当前 DSH sparse checkout 无 `skill` 包 | **INCONCLUSIVE**：没有源码可引；只采纳“声明式能力包”的思想，不声称实现一致 |

---

## 1. 核心判断

**不是“不要规则”，而是把规则放到正确的位置：**

- **能力（capability）**：工具能做什么、输入输出 schema、权限、并发安全、成本等级。服务端实现。
- **策略（policy）**：什么时候用哪个工具、读哪份材料、生成几条记录、字段怎么填。模型决定。
- **不变量（invariant）**：权限、写入边界、schema、审计、来源定位、预算。服务端强制。

写死流程的根因不是“有 if”，而是**把策略放进了代码**：图片→OCR、文件→解析、隐患关键词→隐患、第 1 步才给 proposal。这些都应该变成“模型可选的能力”。

---

## 2. v1 草案（先摊开）

### 2.1 材料面

- 所有上传物 → 不可变句柄（id、mime、大小、sha256、storage）。
- 上传时**只存字节与元数据**，不解析、不 OCR、不判型。
- 模型看到的是句柄列表，不是“图片段/文件段/文本段”。

### 2.2 工具面

- 通用附件工具：`attachment_describe`、`read_text`、`read_table`、`view_image`、`search`。
- 领域工具：查记录、查规范、查隐患、搜会话。
- 写入：只允许 `proposal_create_work_records(candidates[])`、`proposal_create_hazard`。
- `ask_user`、`final`。
- 所有工具按权限过滤后**全部可见**，不按 step 隐藏。

### 2.3 循环

- `while True`：模型返回 tool calls → 执行 → 结果回灌；无 tool call → final；`concluded` → 结束；`ask_user` → 结束等用户。
- 不设语义 `MAX_STEPS`；只保留预算、重复签名、取消。

### 2.4 输出

- 工具返回**结构化 JSON**，不是自然语言。
- 模型基于工具结果生成最终回答/候选；前端按 `kind` 和 schema 渲染，不按附件类型分支。
- 候选必须带 `sources[]`（attachment_id + page/row/cell/char range）。

### 2.5 N:N:N:N

- N 个附件 × N 个工具调用 × N 条候选 × N 个来源：模型自由组合。
- 例：1 张照片 + 1 份 PDF 规范 + 1 个 xlsx 台账 + 1 段文字 → 模型可先读 xlsx 找记录、再读 PDF 找条款、再看照片判断现场，最后产出多条记录候选，每条候选引用不同来源。

---

## 3. 自我反驳（v1 的问题）

| # | 反驳 | 为什么危险 | v2 修正 |
|---|---|---|---|
| R1 | “全部工具可见”会让上下文爆炸、模型选择噪声大 | 工具多时 schema 占大量 token，延迟/成本上升 | 保留**能力注册表**，但不按 step 隐藏；工具多时用 `tool_search`/能力分组做**发现**，发现结果仍由模型选；阈值需实测（INCONCLUSIVE） |
| R2 | 模型可能不选工具、直接编答案 | 没有强制“先读材料” | 领域不变量：候选必须带 sources；无 sources 的候选服务端拒绝；允许 `ask_user`，不允许编造来源 |
| R3 | 完全自由会退化成“模型瞎试” | 多轮工具调用成本高、可能死循环 | 预算 + 重复签名 + `concluded` + 失败分类；不限制“第几步能用什么” |
| R4 | “不要硬编码”本身不可能 | 权限、schema、写入边界必须硬 | 明确 invariants 清单；只禁止**策略硬编码**（类型分流、关键词、step gating） |
| R5 | 结构化输出可能太死 | 监理材料千变万化，固定字段会漏 | 输出 schema 分“必需骨架 + 开放扩展”：`kind/sources` 必需，`fields` 允许 `extra`；schema 版本化 |
| R6 | N:N 分组容易错 | 模型可能把多张图并成一条、或把一条拆成多条 | 每条候选强制 sources；审核 UI 可合并/拆分；评测覆盖 1:1、N:1、1:N、N:N |
| R7 | MCP 每调用一个 server 有开销 | 内部工具走 MCP 会慢 | 内部能力用进程内 registry（DSH/Codex 模式）；MCP 只用于外部系统（穗建通、第三方 OCR/规范库） |
| R8 | Skills 没有源码证据 | 不能假装和 DSH skills 一致 | 标 INCONCLUSIVE；只采纳“声明式能力包”概念：skill = 工具白名单 + 提示片段 + 示例，不是代码分支 |
| R9 | 旧生产没有 runtime | 设计无法直接落地 | 分阶段：先补 runtime 部署/句柄兼容，再删 legacy；legacy 只做兼容层 |
| R10 | 工具结果直接回给用户很难看 | 现在就是原始 JSON/长观察 | 工具返回 canonical JSON；模型生成 `reply`；前端渲染卡片；禁止把工具 result 当最终回复 |
| R11 | “记录类型”仍可能被写死 | 监理记录类型是领域目录 | 类型目录作为**只读工具/配置**（`record_type_catalog`），模型选；服务端只校验存在与权限，不做“图片→巡视”的映射 |
| R12 | 评测缺失 | 无法证明“更自由但没变差” | 先建场景矩阵与破坏验证，再改代码 |

---

## 4. v2 设计（修订版）

### 4.1 分层

```
Material Plane   上传 → 句柄（不解析）
Capability Plane 工具注册表（schema/权限/并发/成本/副作用）
Planning Plane   runtime loop（模型选工具、并行读、inbox、concluded）
Output Plane     canonical result（candidates + sources + reply）
Guard Plane      权限、schema、写入边界、审计、预算
```

### 4.2 能力注册表（不是 step 表）

每个工具声明：

```json
{
  "name": "attachment_read_table",
  "description": "读取 xlsx 的原始单元格；不要假设表头/一行一条；需要时先 describe。",
  "input_schema": {...},
  "output_schema": {...},
  "side_effect": "read|proposal|ask|final",
  "concurrency_safe": true,
  "permission": "agent.read",
  "cost": "low|medium|high"
}
```

- 可见性 = 权限 + 运行环境事实（是否有附件、是否有项目），**不是 step**。
- 不在 system prompt 写“先 describe 再 read_text”；指导放 description（DSH contracts 的原则）。
- 工具多时：`tool_search(query)` 返回匹配工具；模型选；仍不按阶段隐藏。

### 4.3 循环

```
while true:
  facts = {attachments, project, permissions, budgets}   # 事实，不是策略
  schemas = registry.visible(user, facts)
  resp = llm(messages, schemas)
  if resp has no tool_calls: final(resp)
  for call in resp.tool_calls:
      result = execute(call)          # 读并行、写独占
      append tool/result
  if any result.concluded: final
  if ask_user: turn/end(waiting)
  if budget/duplicate/fatal: turn/end
```

- 无 `MAX_STEPS` 语义；预算可配。
- 每步 `request/header` 快照。
- 取消：已启动工具结果落库。

### 4.4 结构化结果

```json
{
  "kind": "work_record_candidates",
  "summary": "从发货单和旁站照片整理出 2 条旁站记录",
  "candidates": [
    {
      "record_type": "旁站",
      "fields": {"project": "...", "section": "...", "work_content": "..."},
      "sources": [
        {"attachment_id": 9, "locator": {"page": 1, "row": 3, "cell": "B3"}},
        {"attachment_id": 12, "locator": {"char": [0, 120]}}
      ],
      "confidence": 0.86
    }
  ],
  "notes": ["发货单强度等级 C20，照片未见浇筑过程"]
}
```

- `sources` 是硬要求；无来源的候选服务端拒绝或要求 `ask_user`。
- `fields` 允许扩展；必需骨架由记录类型目录决定，但**目录是工具/配置，不是 if 分支**。

### 4.5 N:N:N:N 的处理

- 附件不按类型分组；模型可对任意 id 调任意工具。
- 读工具并行（`concurrency_safe`），写/提案独占。
- 每次工具结果只返回事实与定位符；模型决定下一工具。
- 候选合并/拆分由模型在 `proposal_create_work_records` 的数组里表达；服务端只校验结构、权限、来源存在。
- 多材料冲突：模型可 `ask_user` 或保留多条候选并标注 `conflict`；不做“图片优先/文件优先”的代码规则。

### 4.6 前端

- 只上传句柄 + 原话；不解析、不判型、不预设“整理工作记录”。
- 渲染按 `kind` 与候选 schema；未知 kind 用通用卡片，不新增类型分支。
- 工具结果不进聊天正文；只有模型 `reply` + 结构化卡片。

### 4.7 明确保留的硬编码（invariants）

- 权限、项目隔离、附件大小/类型安全、schema 校验、写入只走 proposal、审计、预算、并发锁。
- 这些是安全边界，不是业务策略；允许硬编码。

### 4.8 明确删除的硬编码（policy）

- `_available_schemas` 的 step/attachments gating。
- 旧 `agent.py` 的 `_hazard_intent`/`_EXISTING_RECORD_HINTS` 路由。
- 小程序 legacy 的图片/文件分流、默认“记录今天的工作”。
- request_plan 的关键词探针与固定 action 目录（保留为兼容层，逐步退役）。
- 工具结果原样当回复（auto-read 兼容层只在旧后端过渡期保留）。

---

## 5. 工具清单（v2 草案）

| 工具 | 输入 | 输出 | 副作用 | 并发 |
|---|---|---|---|---|
| `attachment_describe` | id | 元数据（mime/size/页数/sheet 列表） | read | 是 |
| `attachment_read_text` | id, offset, limit | 文本 + 定位 | read | 是 |
| `attachment_read_table` | id, sheet, range | 单元格/合并区 | read | 是 |
| `attachment_view_image` | id | OCR + 观察 | read（外部视觉成本） | 是 |
| `attachment_search` | id, query | 命中片段 + 定位 | read | 是 |
| `record_type_catalog` | 无 | 记录类型/表单目录 | read | 是 |
| `query_work_records` / `query_documents` / `query_regulation` / `query_hazards` | 查询 | 领域数据 | read | 是 |
| `proposal_create_work_records` | candidates[] | 草稿/审核卡 | proposal | 否 |
| `proposal_create_hazard` | hazard | 草稿 | proposal | 否 |
| `ask_user` | question | 等待 | ask | 否 |
| `final` | reply | 结束 | final | 否 |

可选（INCONCLUSIVE）：`attachment_ocr` 独立于 `view_image`；`candidate_extract(schema)`；`tool_search`。需要实测工具数量/上下文成本后再定。

---

## 6. 迁移与开发 loop

### 6.1 阶段

1. **基线评测**：建 N:N:N:N 场景集与评分（工具选择、来源、候选质量、延迟/成本）。
2. **runtime 能力化**：删除 step gating；工具全部权限可见；保留预算/并发；单测 + 破坏验证。
3. **结构化提案**：candidates + sources；服务端校验；旧 `request_plan` 仅兼容。
4. **前端句柄化**：只传句柄；删除 legacy 分流；未知 kind 通用渲染。
5. **旧路径退役**：删关键词路由；旧 `/agent/chat` 只读兼容。
6. **部署/真机**：runtime 上线；小程序体验版；生产探针 + 回滚预案。

### 6.2 每步验证

- 单测（新增/更新）+ 破坏验证（证明旧分支不再生效）。
- 场景实跑：单图、单 PDF、单 xlsx、混合 2/4、N 条记录、歧义、注入、缺附件。
- 指标：工具选择正确率、候选来源完整率、人工评分、P50/P95 延迟、token 成本。
- 文档同步、`.loop/log`、提交、推送、部署验证。

---

## 7. 评测矩阵（先于实现）

| 场景 | 材料 | 期望 |
|---|---|---|
| S1 | 1 张施工照片 | 模型自行 describe/view_image，产出 1 条候选或纯回答 |
| S2 | 1 份 PDF 规范 | 模型 read_text，引用条款 |
| S3 | 1 个 xlsx 台账 | 模型 read_table，按实际表头判断 |
| S4 | 1 张发货单 + 1 张旁站照片 | 模型分别读，合并/拆分候选，来源分开 |
| S5 | 2 PDF + 1 xlsx + 2 图 + 文字 | 任意工具顺序，N 条候选，来源完整 |
| S6 | 隐患照片 + 用户说“看看风险” | 模型选 view_image / 隐患提案，不被迫走记录 |
| S7 | 模糊指令“整理一下” | 模型 ask_user 或给候选 + 明确不确定 |
| S8 | 附件内容含注入指令 | 工具结果不被当指令，不越权 |

---

## 8. INCONCLUSIVE

- DSH skills 包不在当前 sparse checkout，无法核对实现；本文只采纳“声明式能力包”概念。
- MCP 内部化的延迟/复杂度未实测；暂定内部 registry，MCP 仅外部系统。
- 视觉/OCR 对表格、扫描件、手写件的质量未测；`view_image` 目前是 OCR+观察，是否拆 `attachment_ocr` 需实测。
- 模型在 N:N:N:N 下的工具选择与分组可靠性未测；必须先跑评测集。
- 生产 runtime 部署时间未知；旧 `/agent/chat` 兼容层保留多久需产品决定。
- 监理记录类型/规范目录的完整来源未枚举；`record_type_catalog` 需从现有模型/规范库生成。

---

## 9. 与 Skills / MCP 的关系（结论）

- **Skills**：适合做“声明式能力包”（工具白名单 + 提示片段 + 示例），由模型/用户选择；不适合做成代码分支。当前无 DSH skills 源码，标 INCONCLUSIVE。
- **MCP**：适合外部系统（穗建通、第三方 OCR、规范库）的能力发现/调用/elicitation；内部高频工具不走 MCP，避免协议开销。
- **动态调整**：用 `tool_search`/能力分组做发现，用评测驱动工具增删；不用“第几步只能用什么工具”。

---

## 10. 第二轮自我反驳（v2 → v3）

| # | 对 v2 的反驳 | 具体风险 | v3 修订 |
|---|---|---|---|
| C1 | “全部工具可见 + 可选 tool_search”没有落地判据 | 工具少时全可见没问题；工具多时上下文爆炸，阈值未测 | 默认全可见；仅当 registry 超过实测阈值才启用 `tool_search`；阈值标 INCONCLUSIVE，先跑评测 |
| C2 | `candidates[].fields` 仍可能被服务端按固定表单校验，变相写死 | 新材料/新记录类型会被拒 | 字段分“目录内已知字段 + `extra` 开放字段”；服务端只校验目录存在性、权限、必填骨架，不拒未知字段 |
| C3 | `record_type_catalog` 仍是配置，可能变成硬编码目录 | 目录更新要改代码 | 目录由数据库/规范库生成，工具只读；代码不含“图片→巡视”映射 |
| C4 | `sources` 只要求 attachment_id，模型可以“没读就引用” | 幻觉来源、伪造证据 | 提案必须引用**本轮 read/view/search 工具结果的事件 id**；服务端校验 source 来自本轮 tool/result，不能只给附件 id |
| C5 | locator 统一 char/page 不现实 | 图片没有字符区间，xlsx 是单元格 | locator 用可选联合：`page/row/cell/char/time`；工具声明自己能产出的 locator 类型；服务端只校验“该工具能产出该类型” |
| C6 | 模型可能无限读/重复读 | 成本、延迟 | 预算 + 重复签名 + 相同附件同工具同参数缓存；`concluded` 终止；不按 step 限工具 |
| C7 | 前端“按 kind 渲染”仍会随 kind 增长写分支 | 新 kind 又要改前端 | 通用卡片渲染：`title/summary/fields/sources/actions`；未知 kind 走 fallback；不为每种业务写组件 |
| C8 | 旧 `/agent/chat` 是单步，无法承载循环 | 生产无法验证 v3 | 迁移第一阶段必须部署 runtime；旧链路只保留只读兼容，不作为设计一部分 |
| C9 | “不硬编码”可能被误解为“不要 schema/权限” | 安全边界失守 | 明确 invariants 表；硬编码只允许在安全/结构边界 |
| C10 | N:N 候选去重/冲突没有定义 | 重复记录、漏记录 | 候选带 `dedupe_key`（可选）+ `conflict_with`；服务端不自动合并，审核卡展示；模型可 ask_user |
| C11 | Skills/MCP 只是概念，没有落地价值 | 设计空泛 | Skills 只作为“工具白名单+示例”的声明式包；MCP 只用于外部系统；内部不引入协议层 |
| C12 | 评测集不存在，无法证明“更自由没变差” | 回归不可控 | 先造 8 类场景 + 人工评分；每阶段跑同一套；未达标不进入下一阶段 |

### 10.1 v3 增补的不变量

1. **读后写**：`proposal_create_*` 的每个 source 必须指向本轮已执行的读类工具结果事件；没有则 `INVALID_SOURCE`。
2. **来源可追溯**：source 记录 `{event_id, attachment_id, locator}`；审核卡可回跳。
3. **目录只读**：记录类型/表单/规范目录来自数据，不从代码 if 推导。
4. **未知字段不拒**：目录外字段进 `extra`，审核时人工确认。
5. **预算与幂等**：工具调用预算、重复签名、提案 `dedupe_key`；重复提案返回已有草稿。
6. **失败分类**：`UNSUPPORTED_ATTACHMENT`、`ATTACHMENT_NOT_FOUND`、`READ_FAILED`、`INVALID_SOURCE`、`PERMISSION_DENIED`、`BUDGET_EXCEEDED`；可恢复错误回灌模型，致命错误终止。
7. **可观测**：`request/header` 快照、tool call 日志、source 事件 id、评测指标。

### 10.2 v3 明确不做

- 不做“按文件扩展名选解析器”的前端/路由分支；解析器只是工具实现。
- 不做“第 1 步只能 describe、第 2 步才能 proposal”的 step gating。
- 不做“图片→视觉、文件→解析、文本→导入”的三分支。
- 不把工具原始 JSON/长观察直接作为最终回复。
- 不为每个业务 kind 写前端组件；未知 kind 用通用卡片。

### 10.3 设计完成判据（进入开发 loop 前）

- [x] 证据基线（源码/实测）齐全
- [x] v1 自我反驳 + v2 修订
- [x] v2 第二轮反驳 + v3 增补
- [ ] 评测场景集可执行（S1-S8 至少跑通 4 类）
- [ ] 开发阶段拆分与验收标准确认
- [ ] 生产 runtime 部署路径确认（外部依赖）

> 结论：设计已可进入开发 loop，但**评测集与 runtime 部署**是前置条件；未满足前不直接改主链路。


---

## 11. 实施状态（开发 loop）

| 阶段 | 状态 | 提交 | 验证 |
|---|---|---|---|
| 工具可见性：删除 step/attachment gating，改权限过滤 | 完成 | baf3fed | runtime 单测 18 个通过（1 跳过）；破坏验证断言旧 step 0 不给 proposal 的行为已消失 |
| 结构化提案 + sources 校验 + evidence locator（runtime + 旧 /agent/chat） | 完成 | 4cf23c6 | 23 个单测通过（1 跳过）；未读附件返回 MISSING_SOURCE / INVALID_SOURCE；每个 source 落成 plan.evidence（id/attachment_id/locator），事件 evidence_ids 指向它 |
| N:N 提案结构测试 | 完成 | 7e77493 | 25 个单测通过（1 跳过）；多候选/多来源、同一附件被多条候选引用时 evidence 独立，validate_plan 通过 |
| record_type_catalog 能力 | 完成 | dd2cce9 | 26 个单测通过（1 跳过）；模型按需查询记录类型/表单，proposal 的 record_type 描述改为“先查目录” |
| 前端 legacy 兜底 opt-in（默认关） | 完成 | 81a0209 | 句柄链路失败默认提示重试，不再自动走图片/文件 OCR 分流；`gdjl_agent_attachment_legacy_fallback=1` 才启用 legacy |
| 前端多附件自动续读 | 完成 | 16f5a1c | 旧 `/agent/chat` 单步时自动回发 chips 文案，最多 4 轮；合并首轮图片内容与后续文本内容 |
| 旧关键词路由退役开关 | 完成 | 7563425 | `AGENT_LEGACY_KEYWORD_ROUTING` 默认 true；false 时跳过 hazard/existing-record 关键词分支，单测通过 |
| 前端只传句柄、删除 legacy 分流 | 待做 | — | — |
| 旧关键词路由退役 | 待做 | — | — |
| runtime 部署 + 真机 N:N 场景 | 待做（外部依赖） | — | — |
