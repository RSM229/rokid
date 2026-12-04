# 小程序监理 Agent 统一运行时（UMAR）设计 v1

- 日期：2026-12-04
- 范围：只覆盖微信小程序；Web 不在本次迁移范围
- 状态：设计稿（尚未开发）
- 约束：复杂不简化、不猜测、每轮先读既有实现、破坏验证、无子智能体、PowerShell 中文/引号一律走 `.cjs/.rs` 文件

---

## 0. 先说结论

当前问题不是“历史缓存坏了”，而是**两条 Agent 链路并存、写两套存储**：

- 旧 `/agent/chat`：单步执行 + 关键词意图路由，写 `AgentConversationMessage`（历史表）
- 新 `/agent/runtime/chat`：ReAct 多步 + 原生工具调用，只写 `agent_session_events`，不写历史表

小程序现状：

| 入口 | 当前链路 |
|---|---|
| 纯文字聊天 | 旧 `/agent/chat`（`handleLlmChat`） |
| 附件 | 新 `/agent/runtime/chat`（`sendRuntimeAttachments`） |
| 语音/照片素材 | 旧 `/agent/chat`（`runAgentWithMaterial`） |
| 表单提交 | 旧 `/agent/chat` |
| 文件导入/生成 | 旧 `/agent/chat` |

因此：

- 打字聊天有历史，但都是旧 `wx-*` 会话
- 附件/素材会话没有历史，历史列表看不到
- `restoreLatestConversation` 还会自动恢复最近一条旧会话，看起来像“新对话打开旧历史”

实测证据：

```
real-docx-1        messages=0   events=39
real-colloquial-1  messages=0   events=21
real-photos-2      messages=0   events=46
summaries 只返回 wx-1796... 旧会话
```

设计目标不是“再加一个功能”，而是**收成一条小程序运行时**：

1. 小程序只调用一个入口
2. 只有一套会话历史写入
3. 能力（工具/Skills/MCP）注册化、可发现、可渐进披露
4. 旧链路只作为迁移期兼容，不再被小程序调用

---

## 1. 证据与现状（源码/实测）

### 1.1 小程序入口

`wechat-miniprogram/miniprogram/pages/agent/index.ts`

- `1747`：纯文字调用 `handleLlmChat`
- `4317`：`handleLlmChat`
- `4333`：旧 `/agent/chat`
- `1760`：`sendRuntimeAttachments`，只有附件走 `/agent/runtime/chat`
- `3726`：`runAgentWithMaterial`，走旧 `/agent/chat`
- `4105`：`submitAgentForm`，走旧 `/agent/chat`
- `4684`：`startAttachmentImport`，走旧 `/agent/chat`
- `4811`：`generateRecordFromFile`，走旧 `/agent/chat`
- `1424`：`restoreLatestConversation` 自动恢复最近会话
- `6442`：`newChat` 只清前端状态，不解决服务端历史缺失

### 1.2 后端

`cloud-backend/app/routers/agent.py`

- `3691`：runtime/chat 调 `agent_runtime_v2.run`，之后直接返回
- `3736`：runtime/chat/stream 只 `append_conversation_response`（助手），不写用户消息
- `2349`：旧 `/agent/chat` 写用户消息
- `3953`：旧 `/agent/chat` 写助手回复

`cloud-backend/app/services/agent_tools.py`

- `4014`：`list_conversation_summaries` 只读 `AgentConversationMessage`
- `4091`：`get_conversation_detail` 只读 `AgentConversationMessage`
- `3835`：`record_conversation_message` 写用户消息 + `AgentConversationMessage`

结论：历史接口和 runtime 没有共用写入点。

### 1.3 设计文档漂移

`docs/agent-runtime-fusion-design.md:259-260` 写：

- step7 纯文本统一入口“已完成”
- step8 前端统一入口“已完成”

但源码显示：小程序纯文字仍是 `/agent/chat`，只有附件走 runtime。该状态表与代码不一致，属于文档漂移，必须在本次设计里修正，不能当既成事实。

### 1.4 Skills / MCP / DSH / Codex 参考证据

#### Codex Skills（本机有技能产物，无源码）

`C:\Users\NJHTR\.codex\skills\.system\skill-creator\SKILL.md`

- `30-46`：技能是目录：`SKILL.md` + `agents/` + `scripts/` + `references/` + `assets/`
- `48-60`：三阶段渐进披露：name/description → SKILL.md → references/scripts/assets
- `62-68`：scripts 用于确定性重复逻辑
- `70-80`：references 按需读取
- `94-100`：`agents/openai.yaml` 控制 UI 元数据与隐式调用策略
- `14-28`：技能只写“会改变模型决策”的非显然信息，保持范围，不把偏好变全局规则

`imagegen/agents/openai.yaml` 证据：`interface.display_name/short_description/icon/default_prompt`，以及 `policy.allow_implicit_invocation` 的存在。

结论：Skills 适合做**领域 playbook + 按需参考**，不适合做“文件类型 → 流程”的硬路由。

#### Codex MCP（本机有配置与运行日志，无源码）

`C:\Users\NJHTR\.codex\config.toml:14-22`

```toml
[mcp_servers]
[mcp_servers.node_repl]
args = []
command = '...node_repl.exe'
env_vars = [...]
startup_timeout_sec = 120
[mcp_servers.node_repl.env]
...
```

日志中出现：

- `mcpServerStatus/list`
- `codex_mcp::rmcp_client`
- `rmcp::service`

可确认的只是：Codex 用**配置驱动的 MCP server 生命周期 + 状态查询 + 独立 client**；更细的协议实现本机没有源码，标 **INCONCLUSIVE**。

#### DSH 工具契约（有源码）

`tmp/dsh-git/packages/core/tools/src/contracts.ts:56-69`

- `ToolDefinition extends ToolSchema`
- 必填 `output.schema`（canonical output contract）
- `execute(args, exec)`
- `isConcurrencySafe?`
- `presentCall? / presentResult?`
- `timeoutMs?`
- “model-visible ⟺ logged”，prompt guidance 只在该 scope 可见时渲染

DSH 的 `packages/skill/` 与 `packages/mcp/` 在本机 sparse checkout 中不存在；只能看到工具目录里出现 `skill`、`list_mcp_resources`、`read_mcp_resource` 名称（`packages/core/tools/tests/gen-tool-catalog.spec.ts:34-38`）。因此 DSH 的 Skills/MCP **实现细节标 INCONCLUSIVE**，只采纳其工具契约思想。

---

## 2. 设计原则

1. **单一入口**：小程序只认一个 Agent API，不再按功能分旧/新。
2. **单一写入**：一轮对话 = 一个事务，事件 + 历史投影同源；历史接口只读投影。
3. **能力注册化**：工具、Skills、MCP 统一成 capability manifest；模型只看目录，按需加载。
4. **渐进披露**：默认只给 name/description/when/what；正文、参考、脚本按需读取。
5. **模型决策，服务端守约**：模型选能力；服务端做 schema、权限、副作用、审批、来源校验。
6. **不为文件类型写死**：附件只给句柄；模型用 `attachment_*` 自选读取。
7. **迁移期兼容，不污染主路径**：旧接口只服务 Web/回退；小程序契约禁止调用。
8. **可观测**：每个 turn/step/tool/approval 都有事件；所有 model-visible 输入可回放。

---

## 3. 目标架构

```
小程序
  services/agentClient.ts  (唯一入口)
        │  TurnRequest { text, attachments[], mode?, clientTurnId }
        ▼
POST /api/agent/runtime/chat
        │
        ▼
Turn Orchestrator
  ├─ Context Assembler (project/user/session/attachments/history summary)
  ├─ Capability Registry (tools + skills + resources + mcp)
  ├─ Policy (role/project/side-effect/approval/budget)
  ├─ Model Adapter (native tool_calls; protocol normalization)
  ├─ Executor (parallel-safe reads / exclusive writes; schema/output validation)
  ├─ Proposal / Approval Gate
  └─ Recorder (session events + history projection in one transaction)
        │
        ├─ Local tools (record/document/hazard/collab/attachment/...)
        ├─ Skills (domain playbooks, progressive disclosure)
        └─ MCP Client (phase 2, external servers)
```

### 3.1 小程序侧

新增 `services/agentClient.ts`：

```ts
type TurnRequest = {
  text: string
  attachments?: UploadedAttachmentHandle[]
  clientTurnId: string          // 幂等键
  mode?: 'default' | 'hazard'   // 仅提示，不做路由
}
```

所有入口适配成 TurnRequest：

- 文本：直接
- 语音：转写文本 + 可选音频附件
- 拍照/相册：上传句柄 + 文本
- 文件：上传句柄 + 文本
- 表单：表单值变成结构化 tool input 或文本附件，不再走旧 `form_values`

会话策略：

- `newChat`：清空当前 turn 状态 + 生成新 `conversationId`
- 不自动恢复旧会话；只有用户点“历史”才恢复
- 历史列表只读服务端投影；本地缓存只做离线草稿，不作为真源

### 3.2 后端唯一入口

`POST /api/agent/runtime/chat`

要求：

- 空 `conversation_id` 拒绝
- `clientTurnId` 幂等：同 turn 重试不重复写历史/不重复建记录
- 返回统一 `AgentTurnResponse`：reply/cards/actions/review_plan/proposal(s)/usage/history_saved

旧 `/agent/chat`：

- 迁移期保留给 Web/旧客户端
- 小程序代码中禁止出现 `/agent/chat`
- 后端加 `deprecated` 标记与调用来源统计
- 待 Web 迁移完成后再删除；不在本轮强删，避免破坏 Web

> 自我反驳见 §5：用户说“Web 不关心”，但直接删后端会破坏 Web；因此设计选择“小程序先切断，后端旧接口保留只读兼容”，而不是立即删除。

### 3.3 历史：单一写入 + 投影

现状：

- runtime 写 `agent_session_events`
- 历史接口读 `AgentConversationMessage`

目标：

- `agent_session_events` 仍是权威事件流
- `AgentConversationMessage` 作为 **materialized projection**
- runtime 每轮成功后，在同一事务写：
  - `user/message`
  - `assistant/message`
  - `AgentConversationMessage` 两条投影
- 幂等键：`conversation_id + clientTurnId + role`
- 历史 API 不改查询，继续读投影；旧数据仍可读

不在本轮做“事件流完全替代投影”的大改；先让 runtime 补写投影，风险最小。

流式入口：

- 必须补写用户消息
- 助手消息仍由 `append_conversation_response` 写
- 失败回滚：不留下半条历史

### 3.4 能力注册表（Capability Registry）

统一 manifest：

```ts
type CapabilityKind = 'tool' | 'skill' | 'resource' | 'mcp_tool'

interface CapabilityManifest {
  id: string                    // local: record.create; mcp: mcp__server__tool
  kind: CapabilityKind
  name: string
  description: string           // 模型可见，短
  whenToUse?: string            // 路由提示
  inputSchema: JSONSchema
  outputSchema?: JSONSchema
  sideEffect: 'read' | 'write' | 'irreversible'
  approval: 'none' | 'proposal' | 'explicit'
  permissions?: string[]
  concurrencySafe: boolean
  source: 'local' | 'skill' | 'mcp'
  version: string
}
```

注册表职责：

- 合并本地工具 + Skills + MCP
- 按项目/角色/权限过滤
- 只把 `name/description/whenToUse` 放进模型目录
- 详细 schema 在调用时校验
- 版本变更产生 `capabilities/changed` 事件

### 3.5 Skills

采用 Codex 的目录规范，但落在后端仓库：

```
skills/
  supervision-records/
    SKILL.md
    references/
      acceptance.md
      observation.md
      witness.md
      station.md
    assets/
      templates/...
  hazard-review/
    SKILL.md
    references/
  document-workflow/
    SKILL.md
```

`SKILL.md` frontmatter：

```yaml
---
name: supervision-records
description: 监理记录整理与字段填写：根据材料判断验收/旁站/巡视/见证，生成候选并标注来源。
when_to_use: 用户要求整理、补录、生成监理工作记录时
version: 1
---
```

模型可见：

- `skill` 工具的目录：name + description + when
- `skill_load(name)` 加载 SKILL.md 正文
- `skill_read(name, path)` 读取 references/assets

约束：

- Skills 只提供**决策指导/参考/模板**，不直接写库
- 不按文件类型建 skill；一个“记录整理”skill 覆盖四类记录
- 表单字段仍以服务端 `record_field_spec` 为唯一契约，skill 只解释怎么填
- 不执行任意脚本；如确需脚本，走白名单服务端函数

### 3.6 MCP

分两阶段：

#### 阶段 A（MVP，不接外部 MCP）

- 本地工具全部按 MCP 风格 manifest 描述（name/description/inputSchema/outputSchema/annotations）
- 注册表内部支持 `tools/list`、`tools/call` 语义
- 先解决单一入口、历史、Skills

#### 阶段 B（外部 MCP）

- `McpServerConfig`：id/transport(stdio|http)/command/args/env/timeout/enabled/projectAllowlist
- 生命周期：start → initialize → tools/list → 缓存 → tools/call → stop
- `tools/list_changed` 触发注册表刷新
- 命名空间：`mcp__<server>__<tool>`
- 权限：server 级 allowlist + tool 级 sideEffect/approval
- 失败隔离：MCP 挂了不影响本地工具；状态进 `mcp/status`
- 审计：每次调用记录 server/tool/args hash/result status
- 密钥：环境变量/密钥表，不进日志

不把 MCP 直接暴露给模型：先由注册表过滤、改写成统一 capability，再给模型。

### 3.7 动态调整

“动态”分三层，不混在一起：

1. **能力发现动态**：MCP `tools/list_changed`、Skills 版本变更 → 注册表刷新
2. **选择动态**：模型根据 when/description 选 skill/tool；服务端按上下文过滤可见能力
3. **执行动态**：工具结果/冲突/缺字段 → replan；达到预算/重复调用则停止并追问

不做“关键词 → 固定流程”的动态路由；动态只发生在能力可见性和模型决策层。

### 3.8 权限与审批

- `read`：直接执行
- `write`：默认返回 proposal/review_plan，用户确认后执行
- `irreversible`：必须显式确认 + 审计
- 审批校验在**执行操作本身**，不靠 prompt 过滤
- 小程序 UI 同时支持 `review_plan` + `proposals[]`（已有）

---

## 4. 迁移与开发计划

### Phase 0：契约与埋点（1 loop）

- 定义 `AgentTurnRequest/Response`、`CapabilityManifest`、`clientTurnId`
- 给旧/新入口加来源统计
- 修正 `agent-runtime-fusion-design.md` 的漂移状态
- 测试：静态检查小程序不得出现 `/agent/chat`

### Phase 1：历史统一（1-2 loop）

- runtime/chat 写 user+assistant 投影
- runtime/chat/stream 补 user
- 幂等键
- 测试：
  - 新建会话 → 发消息 → 历史列表出现
  - 历史详情消息顺序/角色完整
  - 重试同一 clientTurnId 不重复
  - 旧 `/agent/chat` 历史仍可读

### Phase 2：小程序纯文字切 runtime（1 loop）

- `handleLlmChat` → `agentClient.sendTurn`
- 保留旧接口开关但默认不走
- 测试：知识问答、记录整理、导航、停止生成、历史恢复

### Phase 3：语音/素材/表单/导入切 runtime（2-3 loop）

- `runAgentWithMaterial`：material/prefill 改为附件句柄 + 结构化提示
- `submitAgentForm`：表单值改为 tool input（服务端校验）
- `startAttachmentImport`/`generateRecordFromFile`：统一附件句柄
- 每切一个入口：破坏验证 + 回归

### Phase 4：Skills 注册表（2 loop）

- 目录结构、manifest、`skill` 工具、渐进披露
- 先落 `supervision-records`、`hazard-review` 两个 skill
- 测试：模型只在需要时加载；不按文件类型路由；字段仍由服务端契约校验

### Phase 5：MCP（可选，2-3 loop）

- 先内部 MCP 风格 registry
- 再接 1 个测试 MCP server（stdio），验证 discovery/status/timeout/allowlist
- 不接生产外部 server，直到安全评审

### Phase 6：删旧（1 loop）

- 小程序零 `/agent/chat`
- Web 若未迁，后端旧接口继续只读兼容；不强行删
- 删除旧关键词路由/legacy memory 读取（需先确认无调用）
- 保留 `AgentConversationMessage` 历史投影

---

## 5. 自我反驳与修正

### 反驳 1：MCP + Skills + 事件溯源，是否过度设计？

是，若一次性全做。

修正：

- MVP 只做“历史统一 + 单一入口 + 能力注册表骨架”
- Skills 先做目录/加载，不做脚本执行
- MCP 只做内部契约，不接外部 server
- 事件溯源不做大改，先用投影补写

### 反驳 2：Skills 会不会又变成按记录类型写死？

会，如果每个类型一个 skill 并强制路由。

修正：

- 只建“记录整理”领域 skill
- 四类记录差异放 references，由模型按材料选择
- 字段/表式仍由 `record_field_spec` + `form_routing` 服务端校验
- skill 不决定 record_type，模型决定

### 反驳 3：删除旧 `/agent/chat` 会破坏 Web

是。用户说不关心 Web，但删除后端会影响 Web。

修正：

- 小程序先切断旧接口
- 后端旧接口标记 legacy，继续服务 Web
- 删除放到 Web 迁移后，不在本轮
- 小程序契约测试确保零调用

### 反驳 4：runtime 写历史会不会和旧链路双写？

会，如果同一会话同时被新旧调用。

修正：

- 小程序单入口后不会双写
- 幂等键 + 写入前去重
- 旧链路写历史时检查同 turn 是否已有 projection
- 迁移期监控双写计数

### 反驳 5：模型协议不稳定，靠 fallback 会掩盖问题

是。之前 XML/DSML 就是例子。

修正：

- 协议适配放 gateway，记录 provider/finish_reason/是否 fallback
- fallback 只做最后防线，指标告警
- 测试必须走原生 tool_calls；fallback 单测独立

### 反驳 6：Skills/MCP 参考是否过度依赖二手结论？

- Codex 有技能产物和 MCP 配置，但无源码 → 只采纳可验证的目录/配置/状态模式
- DSH 有工具契约源码，但 skill/mcp 包缺失 → 只采纳 ToolDefinition 契约
- 其余标 INCONCLUSIVE，不写成“Codex/DSH 就是这样实现的”

---

## 6. 验收标准

### 功能

- 小程序纯文字、附件、语音、表单、导入全部走同一入口
- 新建会话后历史列表出现，详情角色/顺序完整
- 重试不重复历史、不重复建记录
- 旧会话仍可查看

### 质量

- 真实素材回归：XLSX/PDF/DOCX/图片/N:N 全通过
- 四类记录 e2e 4/4
- API 回归 13/13
- 小程序单测 202/202、tsc=0、preview 构建通过
- 无 `/agent/chat` 出现在小程序源码

### 破坏验证

- 同一 clientTurnId 并发重试
- provider 返回空 tool_calls/DSML
- MCP server 超时/崩溃（Phase 5）
- 权限拒绝/审批拒绝
- 历史写入失败回滚
- 会话项目不匹配 409

---

## 7. 开放问题 / INCONCLUSIVE

1. **INCONCLUSIVE**：DSH `packages/skill/`、`packages/mcp/` 实现不在本机 sparse checkout；只能参考工具契约与目录名。
2. **INCONCLUSIVE**：Codex 源码不在本机；Skills 结论来自 `.codex/skills` 产物，MCP 结论来自 `config.toml` 与运行日志，不是源码。
3. **INCONCLUSIVE**：MCP `tools/list_changed`、状态机细节未在本机源码验证；按 MCP 通用协议设计，Phase 5 需用真实 server 验证。
4. 旧 `/agent/chat` 是否在 Web 之外还有其他客户端调用：当前只确认 Web 与小程序；其他端未排查。
5. 小程序是否还有隐藏的 `/agent/chat` 调用：需静态扫描 + 构建产物扫描确认。

---

## 8. 下一步

先做 Phase 0 + Phase 1：

1. 写契约/静态检查
2. runtime 写历史投影 + 幂等
3. 新建会话→发消息→历史列表/详情实测
4. 再切纯文字

不先动 MCP/Skills 实现，避免在历史没修好时叠加复杂度。

---

## 9. v2 定稿修正（自驳后）

### 9.1 修正后的核心决策

| v1 倾向 | 自驳 | v2 定稿 |
|---|---|---|
| 一次引入 Skills + MCP + 能力注册 | 过度设计、延迟高、风险叠加 | 先做“历史统一 + 单入口 + 能力 manifest 骨架”，Skills 第二，MCP 第三 |
| 事件流完全替代历史投影 | 改动大、旧数据风险 | 事件流仍权威，`AgentConversationMessage` 作为投影；runtime 补写投影 |
| 按记录类型拆 Skill | 会重新硬编码 | 只做一个 `supervision-records` 领域 skill，四类差异放 references |
| 直接删旧 `/agent/chat` | 破坏 Web | 小程序先零调用；后端 legacy 只读兼容；Web 迁移后再删 |
| 动态=关键词路由 | 仍是硬编码 | 动态只做能力发现、可见性过滤、模型选择、replan |
| MCP 全量接外部 | 安全/运维未评审 | 先内部 MCP 风格 registry；外部 MCP 仅测试 server |

### 9.2 最终阶段顺序（以此为准）

1. **P0 契约/静态门禁**：小程序禁止 `/agent/chat`；统一 TurnRequest。
2. **P1 历史统一**：runtime 写 user/assistant 投影 + 幂等 + 流式补 user。
3. **P2 纯文字切 runtime**：`handleLlmChat` 改 `agentClient`。
4. **P3 其余入口**：素材/语音、表单、导入逐个切。
5. **P4 Skills**：目录/manifest/`skill`/`skill_read`，先一个领域 skill。
6. **P5 内部 capability registry**：工具 manifest 统一。
7. **P6 外部 MCP**：测试 server 验证 discovery/status/timeout/allowlist。
8. **P7 删旧**：小程序零调用后，后端旧接口按 Web 迁移情况退役。

### 9.3 设计完成的判定

- 本文件 + 源码证据 + 实测数据齐全
- v1 的过度设计已被 §9 收敛
- 每个阶段有可执行验收与破坏验证
- DSH/Codex 无法证明处均标 INCONCLUSIVE
- 不在设计阶段写实现代码

### 9.4 仍需用户确认的两点

1. **后端旧接口**：按设计保留给 Web（推荐），还是你确认 Web 也不用、直接删？
2. **MVP 顺序**：先“历史统一 + 纯文字切 runtime”，Skills/MCP 后置（推荐），还是要求先做 Skills/MCP 骨架？

确认后进入开发 loop：每轮先读上一轮结果 → 选一个垂直切片 → 测试先行 → 实现 → 破坏验证 → 记录 → 更新设计。

---

## 10. 实施进度（每轮更新）

### 10.1 P0 入口棘轮（已完成）

`scripts/mini_agent_endpoint_guard.cjs`：

- 扫描小程序所有 `.ts` 的 `AGENT_CHAT_ENDPOINT` / `/agent/chat`
- 只允许迁移清单内的 6 个函数；新增调用直接失败
- 实测：`total=7`，`allowed=7`，`unexpected=[]`
- 报告：`docs/mini-agent-endpoint-guard.json`

当前旧入口清单：

| 函数 | 调用数 |
|---|---:|
| sendHandleAttachments | 2 |
| runAgentWithMaterial | 1 |
| submitAgentForm | 1 |
| handleLlmChat | 1 |
| startAttachmentImport | 1 |
| generateRecordFromFile | 1 |

### 10.2 P1 历史投影（已完成）

- runtime/chat 成功后写 user+assistant 投影
- request_id 幂等
- 实测：首次 2 条、重试仍 2 条、历史列表可见

### 10.3 P2 纯文字切 runtime（阻塞，未做）

读代码后发现 `handleLlmChat` 会发送 `mentions`（`kb_query/kb_folder/kb_doc`），而 runtime 协议没有 `mentions`，也没有对应的知识库检索工具。

直接切会丢失 @知识库范围。因此 P2 前置条件：

1. runtime 增加 `mentions` 输入，或把 mentions 转成结构化 tool input
2. 增加知识库检索工具（或复用旧检索服务）
3. 真实测试：@知识库问答、普通问答、导航、记录整理

**INCONCLUSIVE**：runtime 现有工具列表中没有知识库检索工具；需要进一步读旧 `/agent/chat` 的 mentions 检索实现后再设计映射。

### 10.4 P2 前置：runtime mentions（已完成）

- `AgentRuntimeRequest` 增加 `mentions`
- runtime `run()` 接收 mentions，复用 `agent_research.research` 注入资料库上下文
- 不新增知识库工具，先保持与旧链路一致的检索来源
- 实测：`kb_query=巡视记录` → 返回《市政监-11巡视记录》要求；历史 `['user','assistant']`
- 结论：P2 不再被 mentions 阻塞；下一步可切 `handleLlmChat`

### 10.5 P2 纯文字切换（代码完成，真机 INCONCLUSIVE）

- `handleLlmChat` 的 `abortableRequest` 改为 `AGENT_RUNTIME_CHAT_ENDPOINT`
- 超时改 `AGENT_RUNTIME_TIMEOUT_MS`
- `mentions` 继续透传，runtime 已支持
- 旧入口棘轮：`handleLlmChat` 消失，剩余 6 处（sendHandleAttachments×2、runAgentWithMaterial、submitAgentForm、startAttachmentImport、generateRecordFromFile）
- 验证：`tsc=0`、`npm test 202/202`、CLI preview 1,558,657B 构建通过
- **INCONCLUSIVE**：未做真机 UI 验证；停止生成、进度上报、历史恢复的页面行为需要在真机确认

### 10.6 P3 其余入口切 runtime（代码完成）

- `startAttachmentImport`：改 runtime，`applyAgentReply` 渲染 review_plan
- `generateRecordFromFile`：改 runtime
- `runAgentWithMaterial`：改 runtime；runtime 新增 material/prefill 结构化上下文
- `submitAgentForm`：改 runtime；runtime 新增 form_values 结构化上下文
- `sendHandleAttachments` 回退：端点也改 runtime
- 入口棘轮：小程序旧 `/agent/chat` 调用 **total=0**
- 验证：`tsc=0`、`npm test 202/202`、preview 1,557,110B
- 后端冒烟：material+prefill+form_values → kind=chat，历史 2 条
- **INCONCLUSIVE**：表单草稿续填、语音素材建档的端到端页面行为未真机验证

### 10.7 P4 Skills（已完成）

- 新增 `cloud-backend/skills/supervision-records/`：
  - `SKILL.md`（领域方法）
  - `references/acceptance.md`、`station.md`、`observation.md`、`witness.md`
- 新增 `app/services/agent_skills.py`：目录扫描、frontmatter 解析、正文加载、引用读取、路径越界拒绝
- 新增工具 `skill_load` / `skill_read`，`concurrency_safe=True`，自动进入 runtime 可见工具集
- runtime 系统上下文追加技能目录；提示词规则 15 指引按需加载
- 单测：3/3（catalog、load/reference、traversal）
- 集成：runtime 实测模型调用 `skill_load` + `skill_read`，返回验收必填字段
- 设计约束：技能只做指导/参考，不写库；不按文件类型路由

### 10.8 P5 能力注册表 + MCP（已完成代码，外部 MCP 默认关闭）

- `app/services/agent_capabilities.py`：统一 ToolSpec + Skill manifest（side_effect/approval/permissions/concurrency/source）
- `/api/agent/tools` 增加 `capabilities` / `skills`，保留旧 `tools` 字段
- `app/services/agent_mcp.py`：
  - `AGENT_MCP_SERVERS_JSON` 配置，未配置不启动进程
  - stdio JSON-RPC：initialize / notifications/initialized / tools/list / tools/call
  - 命名空间 `mcp__<server>__<tool>`，动态 schema、超时、失败隔离
- runtime：每轮 `tools/list` 发现 MCP schema，调用走 registry
- 测试：
  - capability API：`tools=31, capabilities=31, kinds={tool:30, skill:1}`，skills=`supervision-records`
  - MCP 客户端 2/2（fake stdio server：list + call + manifest）
  - runtime 未配置 MCP 冒烟：kind=chat，正常回复
- **INCONCLUSIVE**：未接真实外部 MCP server；配置/权限/密钥/生产开关未验证
- **已补测（fake MCP runtime）**：临时容器 6099 配置 fake stdio server，runtime 成功发现 `mcp__fake__echo` 并调用，返回 `echo:hello`；临时容器已删除
- 真实外部 MCP、生产密钥/权限仍 INCONCLUSIVE

### 10.10 历史投影幂等并发加固

- `record_conversation_projection` 增加进程内按 `(user, conversation, request_id)` 的 `asyncio.Lock`，锁字典用 `WeakValueDictionary`，避免无限增长。
- 同一 `request_id` 并发两个 runtime 请求，实测历史仍为 `['user','assistant']` 2 条。
- **限制**：锁只覆盖单进程；多 worker 由数据库收据表兜底（见 10.13）

### 10.11 破坏验证（Skills/MCP）

- Skills 单测 5/5：catalog、load/reference、缺失引用、缺失技能、路径越界、权限过滤
- MCP 单测 3/3：动态 list/call、manifest、**进程关闭后调用返回 ok=false 而非异常**
- 权限过滤：无权限用户看不到带 permission 的工具，skill 仍可见
- 结论：能力/技能外部依赖失败时隔离，不拖垮 runtime

### 10.13 跨进程幂等收据表

- 新增 `agent_turn_receipts`：唯一键 `(user_id, conversation_id, client_turn_id, role)`，新表由 `create_all` 创建，不改既有表。
- `record_conversation_projection` 先插收据；`IntegrityError` 即跳过，跨 worker 也幂等。
- 实测并发会话收据：`user=1, assistant=1`；历史仍 2 条。
- 进程锁保留，数据库收据为权威。

### 10.14 权限可见性缺陷修复

- 发现：`_available_schemas` 对 `_EXTRA_SCHEMAS` 未做权限过滤，无权限用户仍能看到 proposal 工具 schema。
- 已修：extras 追加前查对应 ToolSpec 的 permission，无权限跳过。
- 测试：`test_agent_runtime_visibility` 2/2
  - DeniedUser：仅无权限要求的工具 + skill 工具
  - AllowedUser：包含 proposal_create_work_records / proposal_create_hazard
- 结论：schema 可见性与执行权限一致，不再泄漏写工具目录。

### 10.15 多附件来源覆盖波动

- 观察：T11（两个附件 → 一条旁站）曾出现 `evidence=1`，重跑恢复 `evidence=2`。
- 判断：模型波动，不是稳定代码缺陷；但来源覆盖对可追溯性重要。
- 加固：提示词规则 16——“本轮读了多个附件时，sources 必须列出每个实际使用的附件”。
- 复跑：T11 `evidence=2`，API 13/13。
- **INCONCLUSIVE**：单次复跑不能证明不再波动；需真实素材回归持续观察。

### 10.16 T11 夹具漂移修正

- 后续 5 次 T11 全为 `kind=chat`、evidence=0；回复“附件 21/22 不在当前会话”。
- 查库：附件 21/22 属 `user_id=1, project_id=15`；T11 用 chief token，项目范围不匹配 → 无法访问。
- 判定：**测试夹具过期**，不是 runtime 产品缺陷；T11 evidence=1 与后续不可读是两件事。
- 修正：API 套件 T11/T12 自播种（inspector 上传 p1/p2），不再依赖硬编码 21/22。
- 复跑：T11 evidence=2（巡视）、T12 隔离 chat、**13/13**。

### 10.17 T11 自播种稳定性样本

- 自播种附件后连续 3 轮（每轮新会话）：
  - `action, evidence=2`
  - `action, evidence=2`
  - `action, evidence=2`
- 3/3 满来源；样本量 3，不能证明长期零波动，但夹具修正后未复现缺失。
- 结论：此前的 evidence=1 与 chat/0 分别来自模型波动与夹具漂移，不能混为一谈。

### 10.18 会话跨项目判定

- `agent_scope.resolve_agent_scope` 逻辑单测 2/2：
  - 同一用户、会话绑定其他项目 → `ConversationProjectMismatch`
  - 未绑定会话 → 允许在当前项目继续
- **INCONCLUSIVE**：HTTP 409 映射未做端到端；生产无“同用户绑定他项目”的真实会话夹具，未造库数据。

### 10.19 历史写入失败韧性

- 非流式 runtime：历史投影写入包 try/except；失败只 `logger.exception` + `rollback`，仍返回 Agent 回执。
- 目的：数据库历史故障不应把已成功的 Agent 动作变成 500。
- 正常路径复测：`kind=chat`，历史 `['user','assistant']` 2 条。
- **INCONCLUSIVE**：未做真实 DB 故障注入；失败分支只有源码证据，没有实测。

### 10.20 历史写入失败注入（staging，PASS）

- 在 staging 把 `agent_turn_receipts` 临时改名为 `_bak`，发 runtime。
- 首次 500：根因是 **staging runtime 旧版**，`run()` 不接收 `mentions`，不是韧性失效。
- 同步最新 `agent_runtime_v2.py` 后重测：
  - 收据表缺失 → HTTP **200**，kind=chat，正常回执
  - 收据表已恢复 `agent_turn_receipts`
- 结论：历史投影失败不再拖垮回执，已实测；同时暴露 staging 版本漂移，已修正。

### 10.21 生产/staging 一致性检查

- 新增 `scripts/check_backend_parity.sh`：对比关键 Agent 文件 sha256（runtime/tools/skills/mcp/capabilities/model/router/SKILL.md）。
- 首次检查：核心 3 文件 SAME，但 staging **缺** agent_skills/agent_mcp/agent_capabilities/skills。
- 补齐并重启后：8 项全部 **SAME**。
- staging `/agent/tools`：`tools=31, capabilities=32, skills=['supervision-records']`。
- 结论：staging 与生产同版，后续 staging 测试结论可信。
- 能力数量差异说明：生产 inspector `tools=31, capabilities=31 (tool30+skill1)`；staging chief `tools=31, capabilities=32 (tool31+skill1)`。差异来自角色权限过滤，不是版本漂移。
- staging 同步后 runtime chat 200，技能/MCP 模块导入正常。

### 10.22 页面自动化覆盖（PASS）

- e2e 路线重构为当前 review_plan 流程：13 变体，确认改为点 `.chat-generate-btn`。
- 覆盖：四类记录、多记录、隐患、知识问答、历史恢复，以及“缺字段不瞎填”的负向用例。
- 结果：`MP_ROUNDS=3` → **39/39 PASS**。
- 发现并修复：
  1. 纯文字 `applyAgentReply` 未挂 `review_plan`，无生成按钮；
  2. `上午/下午` 被当合法时间且可确认 → 服务端加时间格式校验。
- 产物：`e2e/artifacts/loop-2026-12-04T14-18-43/report.html`

### 10.23 页面完整测试套件

- 新增 `e2e/full.cjs`：13 个页面用例，真实 UI 操作 + 每例截图 + HTML 报告。
- 覆盖：新建会话、知识问答、巡视/旁站/验收/见证、多记录、缺时间拦截、隐患建档、附件导入、@资料库、停止生成、历史恢复。
- 结果：**13/13 PASS**。
- 产物：`docs/页面完整测试报告-2026-12-04.html`；原始截图在 `e2e/artifacts/full-2026-12-04T15-04-31/`。

### 10.12 会话 compact/派生测试

- `tests.test_agent_session_events`：5/5 OK
- 覆盖：derive_messages、needs_compact、summarize_surface、会话隔离搜索/compact
- 备注：测试 teardown 有 aiomysql 连接关闭告警，但用例全通过；不影响生产 runtime

### 10.9 P6 旧路径退役（小程序完成，后端保留兼容）

- 小程序移除 runtime 不可用时的旧回退调用；`sendAttachments` 只走 runtime
- 旧入口棘轮：`total=0`，unexpected=0
- 小程序页面移除 `AGENT_CHAT_ENDPOINT` import（常量保留供其他旧客户端参考）
- 旧后端 `/api/agent/chat`、`/api/agent/chat/stream` 标记 `deprecated=True`，并记录调用日志
- 实测：旧 `/agent/chat` 仍 200，Web 兼容未被破坏
- **决策**：没有直接删除后端旧接口；小程序已零调用，Web 迁移后再删。用户如确认 Web 可牺牲，可再执行删除

---

## 11. 轮次收口状态（2026-12-04，80/80）

### 已完成（有源码/实测）

- P0 旧入口棘轮：`scripts/mini_agent_endpoint_guard.cjs`，剩余 6 处旧调用，unexpected=0
- P1 历史投影：runtime 写 user+assistant，request_id 幂等；实测 2 条/重试 2 条/列表可见
- P2 mentions：runtime 接收 mentions，复用 `agent_research`；实测 kb_query 返回资料库规范
- P2 纯文字：`handleLlmChat` 切 `/agent/runtime/chat`；`tsc=0`、`npm test 202/202`、preview 1,558,657B
- P2 后 API 回归：13/13（T13 记录 555）

### 未完成

- P3 语音/素材、表单、导入仍走旧 `/agent/chat`（6 处）
- P4 Skills（目录/manifest/加载）
- P5 内部 capability registry / 外部 MCP
- P6 删旧后端接口（受 Web 依赖限制）

### INCONCLUSIVE

- 真机 UI：停止生成、进度上报、历史恢复、@资料库交互、隐患照片显示
- MCP `tools/list_changed`/状态机细节（本机无 DSH mcp 源码）
- Codex 源码（本机只有技能产物与 MCP 配置）

### 结论

本轮完成“设计 + 历史统一 + 纯文字单入口”的垂直切片；统一运行时尚未全量落地，不应标 complete。剩余工作按 P3→P4→P5→P6 继续。



