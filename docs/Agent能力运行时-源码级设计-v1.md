# Agent 能力运行时 v3 — 源码级设计与落地计划

- 日期：2026-12-05
- 参考：`D:\refs\codex`（OpenAI Codex）、`D:\refs\dsh`（DeepSeek Harness）
- 目标：在现有小程序监理 Agent 上，把工具/检索/上下文/证据/审批做到与 Codex、DSH 同等或更好的完整度
- 结论：**不照搬 Code Mode、不盲目全量 deferred；采用“契约 + 渐进披露 + 管线 + 证据账本 + 上下文预算 + 结构化表格”**

---

## 1. 源码里真正值得抄的 8 个机制

### 1.1 工具定义带“暴露方式”，不是只有 schema

Codex：

- `ToolDefinition { name, description, input_schema, output_schema, defer_loading }`
  - `codex-rs/tools/src/tool_definition.rs:7`
- `ToolExposure`：`Direct / Deferred / DeferredModelOnly / DirectModelOnly / CodeModeOnly / Hidden`
  - `codex-rs/tools/src/tool_executor.rs:49`
- `ToolExposures` 位标志：DIRECT / DEFERRED / CODE_MODE
  - `tool_executor.rs:14`

启示：工具目录不是“全给模型”或“全不给”，而是按暴露面管理。

### 1.2 渐进披露：`tool_search` 只物化命中项

Codex：

- `ToolSearchEntry.search_text` 由 name/description/input schema 拼成
  - `codex-rs/tools/src/tool_search.rs:13`
- 搜索命中后才 `to_loadable_spec()`，并强制 `defer_loading=true`、清空 output_schema
  - `tool_search.rs:98-132`

启示：长尾工具不必进首屏；搜索后再加载，减少 schema token 和误选。

### 1.3 输出契约与“权威结果 vs 日志结果”分离

Codex：

- `ToolOutputSchema` 支持共享 MCP 结构化输出
  - `codex-rs/tools/src/output_schema.rs:7`
- `ToolOutput` 明确：`log_output` 是“故意有损”的诊断，不是权威结果；还有 `output_budget_applied`、`fallback_token_limit_override`
  - `codex-rs/tools/src/tool_output.rs:15-48`

DSH：

- `ToolOutputDefinition`：`schema + render + presentationMeta`
  - `packages/core/tools/src/contracts.ts:18`
- `ToolDefinition.execute` 返回 canonical JSON，schema 强制校验
  - `contracts.ts:75`

启示：工具结果要有 canonical 结构、渲染层、预算标记，不能把任意字符串直接塞回模型。

### 1.4 执行管线：prepare / dispatch / complete + 审批 + 取消

DSH：

- `ToolExecutionPipeline`：prepare、dispatch、complete
  - `packages/core/tools/src/pipeline.ts:261/375/425`
- 审批：`ToolAskResolution`、`serviceAsk`
  - `pipeline.ts:65/522`
- 取消：`ToolCancellationState`、abort 结果
  - `pipeline.ts:71/307`

Codex：

- ToolExecutor 带 `supports_parallel_tool_calls`、environment arguments、signal
  - `tool_executor.rs:119`

启示：工具不是直接 `handler(args)`；要先校验、鉴权、审批、限时、可取消、再做结果规范化。

### 1.5 批量调度：读并行、写屏障、按模型顺序提交

DSH：

- `executeToolBatch`：exclusive barrier，parallel pool 上限 10
  - `packages/core/tools/src/batch.ts:54/24`
- 结果按 model order 提交，abort 时给未执行调用合成结果，保证 replay 合法
  - `batch.ts:117-140`

启示：我们的 runtime 已按顺序执行，但读工具可以并行；写/提案必须独占。

### 1.6 Skill：目录摘要 + 按需加载 + 资源基址 + 调用策略

Codex：

- 系统技能安装、fingerprint marker
  - `codex-rs/skills/src/lib.rs:58-104`
- 显式 mention 选择，路径优先、同名歧义不猜
  - `skills/src/selection.rs:44-112`
- 隐式调用：脚本运行/文档读取识别
  - `skills/src/invocation.rs:26`

DSH：

- SkillSummary 目录只给 name/description/whenToUse/invocation/source
  - `packages/skill/skill/src/index.ts:60`
- `SkillDefinition` 才含正文，`renderSkillContent` 统一 `<skill_content>` 形状
  - `skill/index.ts:90/173`
- `modelInvocable/userInvocable` 分离
  - `skill/index.ts:52`

启示：技能只做“路由摘要 + 按需正文 + 资源基址”，不塞全文进 prompt。

### 1.7 上下文预算：工具结果裁剪/溢出/压缩可重放

Codex：

- `compact.rs`：自动压缩、历史装配、summary prompt
  - `core/src/compact.rs:67/107/179/745`

DSH：

- tool-result pruner：head/middle/tail 裁剪，保留富块顺序，replay-safe shadow-price 事件
  - `packages/compaction/compaction-tool-result-pruner/src/index.ts:43-180`
- `compaction-basic` 有 summarizer/region/answered-route
  - `packages/compaction/compaction-basic/src/*`

启示：长检索结果不能无限回灌；要裁剪 + 溢出句柄 + 可回放事件。

### 1.8 运行记录/回放是一等公民

Codex：

- rollout 持久化、session meta、thread 列表
  - `core/src/rollout.rs` 重新导出 `codex-rollout`
- `codex_thread.rs` 队列、turn admission、rollout path
  - `core/src/codex_thread.rs:874/1402`

DSH：

- SessionEvent / surface node / seq
  - `packages/core/tools/src/batch.ts:19`

启示：我们已有 `AgentSessionEvent`，但缺 `tool/exposure`、`retrieval/plan`、`evidence/add`、`compaction/prune`。

---

## 2. 我们现状与差距

| 能力 | 现状 | 差距 |
|---|---|---|
| ReAct 工具循环 | 有 | 无显式预算/充分性 |
| ToolSpec | 有 name/desc/params/permission/risk/concurrency | 无 output_schema、exposure、approval、render |
| 权限 | `has_permission` + KB ACL | 无 scope/registry 分层 |
| 并发 | `concurrency_safe` 标记 | 实际串行执行 |
| Skills | 目录 + load/read | 无资源基址/调用策略/歧义处理 |
| MCP | stdio client + namespace | 无 deferred/exposure/output schema |
| 历史 | session events + projection | 无 compection/prune 事件 |
| 引用 | `citations` + 过滤 | 无证据账本/引用覆盖校验 |
| 知识检索 | search/read + xlsx 行号 | 无表格 SQL/经验卡 |
| 审批 | 前端 confirm 按钮 | 无通用 approval 管线 |

---

## 3. 目标架构

```
小程序
  → /agent/runtime/chat
      → CapabilityRegistry（scope + permission + exposure）
      → ToolSearch（仅 deferred 长尾）
      → ToolPipeline（validate → acl → approval → execute → output validate → render）
      → RetrievalRuntime（plan / budget / evidence ledger）
      → ContextBudget（spill / prune / compact）
      → SessionEvents（append-only + replay）
```

### 3.1 ToolManifest v2

```python
@dataclass(frozen=True)
class ToolManifest:
    id: str
    name: str
    version: str
    description: str
    when_to_use: str
    input_schema: dict
    output_schema: dict
    risk: Literal["read", "write", "irreversible"]
    permissions: tuple[str, ...]
    approval: Literal["none", "confirm", "step_up"]
    exposure: Literal["direct", "deferred", "hidden"]
    concurrency: Literal["parallel", "exclusive"]
    timeout_ms: int
    max_output_chars: int
    renderer: Callable[[dict], str]
    citations: bool
    source: Literal["native", "skill", "mcp"]
```

兼容现有 `ToolSpec`：先用 adapter 包一层，避免一次性改 33 个工具。

### 3.2 渐进披露

- 默认 direct：记录、提案、知识 search/read、导航
- deferred：
  - MCP 动态工具
  - 低频管理工具（KB 管理、批量导入）
  - 表格 SQL 的细分工具
- 触发条件：工具数 > 40 或 MCP server > 1
- `tool_search(query, limit)` 返回命中 manifest + 下一条消息可加载的 schema；只在本轮有效，不永久改全局
- **安全工具不 deferred**：审批、权限、停止、最终答案

### 3.3 执行管线

```python
async def execute(call, ctx):
    manifest = registry.resolve(call.name, scope=ctx.scope)
    args = validate_input(manifest.input_schema, call.args)
    require_permissions(ctx.user, manifest.permissions)
    if manifest.approval != "none":
        await approvals.request(ctx, manifest, args)
    async with timeout(manifest.timeout_ms):
        result = await manifest.handler(ctx, args)
    validate_output(manifest.output_schema, result)
    rendered = manifest.renderer(result)
    return ToolResult(canonical=result, rendered=rendered,
                      citations=result.get("citations", []),
                      spill=maybe_spill(rendered, manifest.max_output_chars))
```

- 读工具并行（上限 8），写/审批工具 barrier
- abort 时给未开始调用写 `TOOL_ABORTED` 合成结果
- 结果按模型顺序提交，避免乱序

### 3.4 RetrievalRuntime（Agentic Retrieval 完整版）

新增 turn 级状态：

```
RetrievalState:
  queries: []
  sources: []
  evidence: []
  budget: {max_searches, max_chars, deadline}
  sufficiency: unknown|enough|insufficient
```

规则：

- 模型仍自由选工具；runtime 只记录与限流
- 检索工具调用后追加 evidence（source_id/chunk/page/sheet/row）
- 最终回答前：
  - 若本轮有检索且回答无任何引用 → 触发一次“补引用/补检索”反思
  - 若引用 source 不在 evidence → 标 `UNVERIFIED_CITATION`
- 不强制固定“先搜后答”，只做证据校验

### 3.5 证据账本

`EvidenceItem`：

```json
{
  "id": "ev_1",
  "kind": "knowledge|table|regulation|record",
  "source_name": "employee_summary.xlsx",
  "locator": {"sheet": "经验台账", "row": 4},
  "chunk_id": 137927,
  "score": 0.75
}
```

- 工具返回 citations 映射为 evidence
- 最终回复引用 `ev_1` 或文件名
- 前端可展示“来源”
- 评测可算 citation precision/recall

### 3.6 上下文预算

- `max_output_chars`：工具级上限
- 超限：保留头/尾 + `spill://<id>`，模型可 `spill_read(id, offset)`
- 旧工具结果：head/middle/tail 裁剪，写 `compaction/prune` 事件
- 会话 compact：摘要 + 保留 evidence ledger + 最近 N 条
- 所有替换 append-only，可 replay

### 3.7 结构化表格与经验卡

表格：

- xlsx 解析为 sheet/row/cell 结构
- `table_schema(kb_id, doc_id)` 返回列与类型
- `table_query(sql)` 只读、带 kb_id 白名单、行数上限
- 引用精确到 sheet/row

经验卡：

- 离线抽取：场景/专业/工序/做法/依据/结果/来源
- 存 `kb_experience_cards`，保留原文档 locator
- 检索时可先卡片后原文
- 不做“文件类型→固定步骤”的路由

### 3.8 Skills / MCP 补齐

Skills：

- catalog 只给摘要（name/description/whenToUse/invocation/source）
- `skill_load(name)` 返回正文 + resource base
- 同名歧义不猜，返回候选
- `modelInvocable/userInvocable` 分离

MCP：

- 启动时 `tools/list`，manifest 标 `source=mcp`
- 默认 deferred，命中后加载
- 输出按 `mcp_call_tool_result` schema 校验
- 写工具走 approval

### 3.9 Session 事件扩展

新增：

- `tool/exposure`：本轮 direct/deferred 列表
- `retrieval/plan`：query、budget
- `evidence/add`：证据
- `compaction/prune`：裁剪替换
- `approval/request` / `approval/result`

回放时能还原：
- 当时模型看到哪些工具
- 搜了什么、引用了什么
- 哪些结果被裁剪

---

## 4. 与现有代码的映射

| 设计模块 | 现有位置 | 改造方式 |
|---|---|---|
| ToolManifest | `cloud-backend/app/services/agent_tools.py` 的 `ToolSpec` | 包一层 adapter，保留旧字段 |
| 工具注册/权限 | `agent_tools.TOOLS` + `TOOL_BY_NAME` + `has_permission` | 增加 scope/exposure，不破坏现有调用 |
| 执行循环 | `agent_runtime_v2.run` 的 tool_calls 循环 | 抽出 `ToolPipeline`，保留现有事件 |
| 会话事件 | `agent_session_events.append_event` | 增加新事件类型，append-only |
| 历史投影 | `agent_tools.record_conversation_projection` | 不改，补 evidence 引用 |
| 知识检索 | `knowledge_search` / `knowledge_read` | 接入 evidence ledger |
| RAG | `rag_index.search/read_source` | 增加 table/经验卡源类型 |
| Skills | `agent_skills.py` | 补 invocation policy/resource base |
| MCP | `agent_mcp.py` | 补 deferred/output schema |
| 前端引用 | `citations` + `_filter_citations` | 改为 evidence id 渲染 |

---

## 5. 自我反驳：哪些不能照抄

| 诱惑 | 为什么不 | 我们的取舍 |
|---|---|---|
| 照抄 Codex Code Mode / PTC | 需要 JS 运行时、沙箱、嵌套调用，收益主要在编码场景 | 不做；小程序不需要 |
| 所有工具都 deferred | 33 个工具全搜会多一步失败点 | 只有 >40 或 MCP 多 server 才开 |
| 严格 output schema 一次全上 | 现有 33 个工具返回结构不一，会大面积失败 | adapter + 新工具严格，旧工具渐进 |
| 照抄 GraphRAG | 员工总结实体稀疏，构图成本高 | 先结构化表格/经验卡 |
| 自动多智能体 | 小程序单会话、成本和延迟敏感 | 不做 |
| 审批所有工具 | 读工具加审批会拖慢 | 只写/导入/外部 MCP |

---

## 6. 分阶段落地

### P0 契约与证据（1-2 天）

- `ToolManifest` + adapter 包现有 `ToolSpec`
- `ToolResult` canonical：ok/reply/data/citations/error
- output schema 校验（新工具 strict，旧工具 warn）
- 证据账本最小版：citations → evidence
- 验收：33 工具全部可执行；现有测试不回归

### P1 渐进披露（2 天）

- exposure 字段
- `tool_search`（阈值触发）
- 本轮 loaded tools 注入下一条消息
- 验收：工具 >40 时首屏 schema 减少；命中可调用

### P2 执行管线（2-3 天）

- validate → permission → approval → timeout → output validate → render
- 读并行/写 barrier
- abort 合成结果
- 验收：越权/超时/取消/输出非法都有稳定错误码

### P3 上下文预算（2-3 天）

- max_output_chars + spill + spill_read
- tool result prune + compaction 事件
- 验收：长结果不爆上下文；replay 一致

### P4 结构化知识（4-6 天）

- 表格 schema/query 工具
- 经验卡抽取 + 检索
- 验收：表格数字/日期问题准确率对比纯 RAG

### P5 Skills/MCP/评测（3-4 天）

- skill invocation policy/resource base
- MCP deferred/output schema
- 100 题 golden set：recall@5、citation precision、表格 exactness、ACL、延迟

---

## 7. 验收指标

| 指标 | 目标 |
|---|---|
| 工具调用成功率 | ≥99% |
| 非法参数/越权拦截 | 100% 可解释错误 |
| 引用可追溯率 | 回答中来源可定位到文档/行 |
| 表格数字准确率 | 结构化查询 ≥95% |
| 上下文溢出 | 0 次硬失败 |
| 页面回归 | 14/14 保持 |
| 延迟 | 单轮检索 P95 不高于现状 +30% |

---

## 8. 证据边界（INCONCLUSIVE）

- Codex 的 Code Mode/PTC、app-server 生命周期只看了接口与目录，未做行为验证
- Codex 审批/沙箱执行链未完整阅读
- DSH pipeline 的审批完整语义只读到接口与关键函数，未逐行验证
- 上述机制的性能影响未实测
- 本设计尚未落地代码；所有“将如何”均为设计，不是实测结论
