# 架构探查与重构 Loop 设计 v1（2026-12-06）

> 目标：用实际代码证据决定怎么拆，而不是按“文件超过多少行”拍脑袋。  
> 本文件只做探查、候选设计与验证 Loop；不改业务代码。

---

## 1. 实际探查结果

### 1.1 规模（Python AST 统计）

| 文件 | 行数 | 顶层函数 | 顶层类 | app 依赖 |
|---|---:|---:|---:|---:|
| `cloud-backend/app/services/agent_tools.py` | **5912** | **164** | 2 | 31 |
| `cloud-backend/app/routers/agent.py` | **5507** | **104** | 20 | 21 |
| `cloud-backend/app/services/agent_runtime_v2.py` | **1599** | 29 | 0 | 10 |
| `cloud-backend/app/routers/auth.py` | 3397 | 98 | 21 | 16 |

小程序：

| 文件 | 行数 |
|---|---:|
| `pages/agent/index.ts` | **7276** |
| `pages/agent/index.wxml` | 771 |
| `pages/agent/index.wxss` | 747 |
| `services/work-review.ts` | 942 |

`pages/agent/index.ts`：**223 个 `setData`**，20 组 import（request/storage/progress/perf/commands/execution/upload/work-review 等）。

### 1.2 依赖图

对 `cloud-backend/app` 全量 AST 解析：

```
231 modules
1034 import edges
8 个循环依赖（SCC）
```

关键环：

- 54 模块大环（`app.db` + 大量 models）——基础层方向问题；
- 4 模块环：`agent_context / agent_fact_model / agent_item_plan / agent_request_plan`；
- 4 模块环：`routers.form_doc / agent_form_requirements / agent_review_plan / agent_tools`；
- 2 模块环：`routers.auth / routers.project`；
- 其他 4 个 2 模块环。

**8 条 service → router 反向依赖**：

```text
agent_attachment_service -> routers.media
agent_read_tools         -> routers.knowledge_base
agent_refs               -> routers.knowledge_base
agent_tools              -> routers.hazard
agent_tools              -> routers.task
agent_tools              -> routers.form_doc
notification             -> routers.ws
watermark_service        -> routers.ws
```

这说明不是“文件长”，而是**分层方向已经被打破**。

### 1.3 `agent_tools.py` 职责

164 个顶层函数，实际混了：

- Tool registry / ToolSpec；
- 30 个工具实现；
- 会话消息、摘要、草稿、undo；
- 验收/旁站/巡视/见证字段处理；
- 多图拆分、隐患、任务派发、表单/统表；
- 知识库搜索/读取/规则/审批工具；
- 格式化、JSON 解析、日期/时间规范化。

单个函数规模：

- `_create_work_record`：约 1919–2743 行（约 **825 行**）；
- `_create_split_records`：约 1631–1902 行；
- `_generate_document`：约 3197–3359 行；
- `_create_hazard` 等也在同一文件。

这是“一个函数就是一个业务子系统”的信号，不适合继续加。

### 1.4 `routers/agent.py` endpoint

**42 个 endpoint**，实际包含：

- runtime/chat/stream；
- conversations/detail/delete/undo/tools/model-catalog；
- requests/progress/executions；
- review-plans/import-plan（8 个）；
- preferences/project-memories（12 个）；
- request-plan/purpose/drafts。

一个文件同时承担 6 个 API 子域。

### 1.5 变更热点（90 天 git）

| 文件 | 变更次数 |
|---|---:|
| `pages/agent/index.ts` | **310** |
| `routers/agent.py` | **228** |
| `agent_tools.py` | **201** |
| `pages/agent/index.wxml` | 145 |
| `pages/agent/index.wxss` | 138 |
| `agent_runtime_v2.py` | 62 |

高变更 + 高耦合 = 最高风险区，应优先拆。

### 1.6 测试

- 后端 `tests/test_*.py` 数量很多，且大量测试直接 import `app.routers` / `app.services.agent_tools`；
- 本次架构探查没有跑全量测试；
- 重构必须做特征测试/黄金响应，不能只靠现有测试数量判断安全。

---

## 2. 问题本质

不是“几千行不对”，而是：

1. **一个文件有多个变更原因**；
2. **依赖方向被打破**（service 反向依赖 router）；
3. **领域边界不清**（tool、持久化、表单、文档、知识库混在一起）；
4. **前端页面承担 controller + service + view-model + 渲染**；
5. **共享层没有约束**，后续任何优化都更容易继续往大文件塞。

---

## 3. 重构 Loop 设计

采用四个嵌套 Loop，每个 Loop 都有退出条件和产物。

### Loop A：证据 Loop（已执行）

```
量规模 → 量依赖 → 量 endpoint/页面职责 → 量变更热点 → 量测试
→ 输出基线表
```

退出条件：

- 有可复现的数字；
- 有依赖环/反向依赖清单；
- 有热点文件；
- 不靠“感觉哪里乱”。

产物：本文件第 1 节。

### Loop B：候选设计 Loop

对每个候选方案：

```
边界假设 → 目标模块图 → 依赖方向 → 迁移切片
→ 反驳（会不会过度拆分/增加间接层/破坏测试）
→ 选择/淘汰
```

候选：

- A：只按行数拆（淘汰）；
- B：只做 controller/service/repository 分层（不足）；
- C：**领域模块化单体 + 模块内分层**（推荐）；
- D：微服务/事件总线（当前淘汰，成本 > 收益）。

### Loop C：验证 Loop（不改变行为）

每个切片必须在独立分支/worktree：

```
移动代码（只移动，不改行为）
→ import 兼容 facade
→ 目标模块单测 + 原测试
→ API 黄金响应
→ 依赖图复查（环/反向依赖）
→ 文件规模复查
→ Keep or Revert
```

退出条件：

- 目标测试全过；
- 无新增环；
- service→router 边减少；
- API 响应不变；
- 没有为了拆而拆的“空模块”。

### Loop D：反驳 Loop

每个设计必须回答：

1. 拆完后谁负责这个模块？一句话能说清吗？
2. 是否只是把 5000 行变成 10 个互相 import 的 500 行？
3. 是否引入循环依赖/重复工具函数？
4. 是否让测试更难（需要更多 mock）？
5. 是否把事务边界拆坏（尤其 Agent 事件写入）？
6. 是否增加启动/序列化/性能成本？
7. 如果失败，能否一个 commit 回退？

不通过就回退，不进入下一刀。

---

## 4. 候选方案与结论

### A. 只按行数拆（淘汰）

问题：

- 可能把同一业务切成碎片；
- 依赖方向不变；
- service→router 环还在；
- 只改善“看起来”，不改善可测试性。

### B. 纯技术分层（不足）

`router/service/repository` 能改善职责，但：

- `agent_tools` 内部仍是 30 个工具 + 会话 + 表单；
- 领域边界仍不清；
- 前端页面仍巨大。

### C. 领域模块化单体（推荐）

按业务域组织，域内再分层：

```text
app/
  main.py
  core/
    config.py
    db.py
    security.py
    metrics.py

  modules/
    agent/
      api/
        runtime.py
        chat.py
        conversations.py
        requests.py
        review_plans.py
        preferences.py
      application/
        runtime_service.py
        context.py
        prompt.py
        model_call.py
        tool_loop.py
        response.py
      domain/
        validation.py
        plans.py
        records.py
      infra/
        conversation_repository.py
        trace_repository.py
        event_store.py
        model_client.py
      tools/
        registry.py
        read/
        proposals/
        forms/
        attachments/
      prompts/
        system.md
    records/
    projects/
    knowledge/

  shared/
    pagination.py
    text.py
```

原则：

- router 只做 HTTP；
- application 编排用例；
- domain 放纯规则/校验；
- infra 放 DB/模型/事件；
- tools 一个工具一个文件，registry 只注册；
- `shared` 只放真正通用代码；
- 对旧 import 保留 facade，避免一次性改测试。

### D. 微服务/事件总线（当前淘汰）

- 当前是单体 + 3 副本，拆服务会引入分布式事务、消息一致性、部署复杂度；
- 先把模块边界和依赖方向理清，再考虑服务化。

---

## 5. 推荐目标：后端

### 5.1 Tool 层

`agent_tools.py` 拆为：

```text
modules/agent/tools/
  registry.py
  context.py
  read/
    work_records.py
    hazards.py
    documents.py
    knowledge.py
    regulation.py
    approvals.py
    spill.py
  proposals/
    work_records.py
    hazard.py
  forms/
    acceptance.py
    pangzhan.py
    inspection.py
    witness.py
    fields.py
  attachments/
    image_split.py
    vision.py
  documents/
    generator.py
    provform.py
```

迁移顺序：

1. 先抽 registry + ToolContext + 纯格式化；
2. 再抽 read/query 工具；
3. 再抽 proposals；
4. 最后抽最大 `_create_work_record` 和表单/文档（风险最高）。

### 5.2 会话/持久化

```text
modules/agent/infra/
  conversation_repository.py   # 消息、分页、列表、删除
  conversation_cache.py        # Redis 缓存（从 agent_tools 移出）
  trace_repository.py          # request trace/progress
  event_store.py               # session events
```

### 5.3 Router

`routers/agent.py` 拆 6 个 router：

```text
api/runtime.py       runtime/chat/stream
api/conversations.py conversations/detail/delete/undo/tools/model-catalog
api/requests.py      requests/progress/executions/drafts
api/review_plans.py  review-plans/import-plan
api/preferences.py   preferences/project-memories
api/planning.py      request-plan/purpose
```

共用依赖放 `api/deps.py`。

### 5.4 Runtime

`agent_runtime_v2.py` 拆：

- `context.py`：history/context budget/attachment；
- `prompt.py`：system/tools schema/fast path；
- `model_call.py`：limiter + gateway；
- `tool_loop.py`：tool execution；
- `persistence.py`：events/trace；
- `response.py`：cards/actions/citations/finish；
- `runtime_service.py`：只剩编排。

---

## 6. 推荐目标：小程序

`pages/agent/index.ts` 只留生命周期和页面 wiring（目标 <800 行），其余：

```text
features/agent/
  controller.ts          # 页面状态/动作
  message-view.ts        # markdown/blocks/mentions
  progress.ts            # polling/事件/trace
  history.ts             # 分页/恢复/详情
  send.ts                # runtime/附件/legacy 发送
  review.ts              # review plan/evidence/inline review
  attachments.ts         # 上传/队列/识别
components/
  agent-message-list/
  agent-composer/
  agent-progress-trace/
  agent-review-card/
```

现有 `services/agent-progress.ts`、`agent-storage.ts`、`agent-commands.ts`、`agent-execution.ts` 保留并复用，不重复造。

WXML 按组件拆，页面只组合。

---

## 7. 迁移顺序（可回退）

### Slice 0：基线

- 固化 API 黄金响应（runtime/chat、conversations、progress）；
- 依赖图脚本入库；
- 记录文件规模/测试基线；
- 不改代码。

### Slice 1：先破环

- 把 `agent_tools` 从 routers 反向依赖中拔出：
  - `form_doc/hazard/task` 中共享函数下沉到 service/domain；
  - `agent_tools` 不再 import routers；
- 目标：service→router 8→0，新增环 0。

### Slice 2：tools 拆分

- registry/context；
- read 工具；
- proposals；
- forms/attachments/documents。

### Slice 3：conversation/trace 下沉

- 会话读写、缓存、事件、trace 独立；
- 保留 `agent_tools` facade re-export。

### Slice 4：router 拆分

- 6 个 router；
- 端点路径/响应完全不变。

### Slice 5：runtime 拆分

- context/prompt/model/tool loop/persistence/response；
- runtime_service 只编排。

### Slice 6：前端

- controller/service 先抽；
- 再拆组件；
- 页面方法逐步迁移，不同时改行为。

---

## 8. 验收指标（Fitness Functions）

| 指标 | 当前 | 目标 |
|---|---:|---:|
| 后端循环依赖 SCC | 8 | 0（或只保留基础 model/db 1 个并记录） |
| service→router 反向依赖 | 8 | 0 |
| `agent_tools.py` 行数 | 5912 | 删除/仅 facade |
| `routers/agent.py` endpoint | 42 | 6 个 router，每个 <400 行 |
| `agent_runtime_v2.py` | 1599 | <800 编排 + 适配器 |
| 前端 `pages/agent/index.ts` | 7276 | <800 |
| 前端页面 setData | 223 | 不增加（最好下降） |
| 目标/回归测试 | 定向 29 通过 | 不减少，全量按模块跑 |
| API 行为 | — | 黄金响应一致 |

---

## 9. 反驳结论

不推荐：

- 一次性重写；
- 按行数机械切；
- 先拆前端后拆后端（后端契约未稳定）；
- 在没有黄金响应/特征测试时搬 `_create_work_record`；
- 为了“看起来模块化”引入空 service/过度接口。

推荐：

- **先破环，再拆 tools，再拆 router/runtime，最后前端**；
- 每一刀 move-only + facade + 测试；
- 每刀后可回退；
- 以依赖图和 API 行为作为硬门禁。

---

## 10. 待确认

1. 是否接受“领域模块化单体”作为目标，而不是微服务；
2. 是否允许先做 move-only 重构（不改行为/不改接口）；
3. 是否先补 API 黄金响应与全量测试，再动 `agent_tools`；
4. 前端是否接受页面只留 wiring、逻辑进 `features/agent`。

确认后再进入 Slice 0；未确认前不改业务代码。
