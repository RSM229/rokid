# 架构改造设计 Loop 与开发 Loop v2（设计定稿）

版本：v2.0  
状态：设计定稿（D0–D6 完成；D4 的实验门见各工作流）  
适用：`cloud-backend` + `wechat-miniprogram`

> 说明：本设计不再使用并行智能体。此前四个并行审计已被停止，未完成结论不采纳。
> 以下事实来自串行源码检查、`arch_metrics.py`、现有测试与生产约束。

---

## 0. 一句话结论

**要拆，但按领域竖切，不按技术层横切；事务边界必须上移到应用用例的 UnitOfWork；读写可见性靠“短事务 + commit 后副作用 + 版本化缓存 + 必要的行锁/唯一约束”，不能靠猜。**

---

## 0.1 最终目标与完成定义

### 最终目标

把当前系统改造成一个**可验证的领域模块化单体**：

1. 业务动作按领域竖切，接口/应用/领域/仓储/读模型职责分离；
2. 事务边界唯一、可见性有契约、缓存/事件有 after-commit；
3. 数据库关联以 ID/FK 为主，字符串只做稳定业务码/展示快照；
4. 硬编码/魔法值有单一来源，不靠全代码搜索；
5. tools/runtime/router/front 的结构债按 slice 拆完；
6. API/SSE/前端行为有 golden 与回归保护；
7. 性能优化有基线、有实验、不牺牲正确性。

### 完成定义（Definition of Done）

只有以下全部满足，才可称为“架构改造完成”：

**结构**

- `cycles=0`；
- `service_to_router=0`；
- router 中 `select/commit/flush/with_for_update` 为 0（允许 queries 模块）；
- service 中不再有散落 commit（仅 UoW）；
- 关键文件达到约定拆分目标（runtime/router/agent_tools/front），且无新环；
- 新代码符合依赖方向门禁。

**事务/可见性**

- 一个命令一个 UoW，commit 唯一；
- 异常/未 commit 回滚测试通过；
- after-commit 副作用测试通过；
- 缓存 commit 后失效/版本 key；
- 并发/锁/死锁/幂等测试通过；
- API golden 不变。

**数据库**

- 新表符合 W9 规范（基础字段/类型/命名/FK/索引）；
- 新增字符串绑定 = 0；
- 目标 bounded context 完成 expand/contract 迁移；
- orphan/FK/唯一键检查通过；
- 双读差异在阈值内；
- 回滚脚本可用；
- 备份表/RTC 表等 legacy 有明确归属，不误删。

**硬编码**

- 业务状态/角色/权限/表单码/限制有单一来源；
- 新增文件不得新增未登记业务字面量；
- 一次性局部值不被过度抽象；
- 常量模块按域组织。

**测试/观测**

- 全量测试基线稳定；新增失败为 0；
- API/SSE/前端 e2e golden 通过；
- 生产 health 200，错误率/p95 不退化；
- 关键路径有 commit/after-commit/慢查询/SSE/setData 观测。

**文档/回滚**

- 每个 slice 有 ADR/验收/回滚记录；
- 设计与实现偏差已回写；
- 代码/测试/文档已推送 origin main。

### 非目标

- 不追求“文件越小越好”；
- 不引入微服务/全面 CQRS/Event Sourcing；
- 不一次性重写全库 schema；
- 不为性能牺牲事务正确性；
- 不把一次性局部值常量化。

---

## 0.2 串行 Loop 治理

### 硬规则

1. **不使用并行智能体**；需要审计时串行执行。
2. 一轮只做一个 slice，不夹带无关重构。
3. 每轮开始先复核上一轮证据：
   - git HEAD 与 origin；
   - `arch_metrics.py`；
   - API/SSE/前端 golden；
   - 基线失败集合；
   - 上一轮未关闭的实验门。
4. 证据与设计不一致时，**先停，回到设计 Loop**，不硬推。
5. 每轮结束必须留下：
   - 变更文件；
   - 测试/golden 证据；
   - metrics 对比；
   - 回滚点；
   - 设计偏差记录。
6. 失败立即回退；不允许“先合并再修”。

### 每轮准入

- 上一轮验收通过；
- 当前基线可复现；
- slice 的不变量/事务边界/可见性假设已写清；
- 回滚路径已确认。

### 每轮退出

- 目标测试 + 回归 + golden 通过；
- metrics 达到 slice 门禁；
- 生产 health 200 / 无新错误；
- 文档与提交完成；
- 下一轮实验门已更新。

### 动态调整

- 若实验推翻假设：回 D2/D3，重选方案；
- 若基线失败增加：停止重构，先定位；
- 若性能退化：回退该 slice，先建基线；
- 若迁移出现数据歧义：停止切读，保留双写，先清洗；
- 若某个域风险过高：缩小 slice，不降低验收标准。

---

## 1. 设计 Loop（D0–D7）

设计不是写一篇文档，而是一个可反驳的决策循环。

### D0 Frame

每个设计轮必须先写：

- 问题（可观测症状）；
- 不变量（不能变的行为/契约）；
- 成功指标与失败阈值；
- 非目标；
- 回滚边界。

### D1 Evidence

只接受可复查证据：

- 源码行号/调用图/import 图；
- `arch_metrics.py --json`；
- SQL 查询计数、锁、commit 分布；
- 测试基线；
- 生产约束（连接池、隔离级别、副本、超时）。

没有证据的论断标记为“假设”，不得写成结论。

### D2 Diverge

每个问题至少三个候选：

- A 最小改动（move-only/facade）；
- B 目标结构（领域模块 + UoW + repository）；
- C 激进方案（CQRS/outbox/read model/重写）。

写清收益、代价、失效模式、迁移成本、可逆性。

### D3 Refute

固定六个反驳角色：

1. 正确性博士：不变量、边界、错误路径、幂等、权限。
2. 并发/事务审稿人：隔离级别、锁顺序、死锁、读写屏障、缓存时序。
3. 性能工程师：查询数、N+1、连接池、SSE 背压、setData、CPU 阻塞。
4. 运维/故障注入：重启、部分失败、超时、重试、回滚、观测。
5. 迁移审稿人：facade、测试路径、旧调用、数据兼容。
6. 前端体验审稿人：小程序生命周期、this、渲染、弱网、包体积。

每条反驳必须有反例/触发条件/现有测试能否发现/是否阻断当前 slice。

### D4 Experiment

只做最小可证伪实验：

- 预期结果；
- kill criteria；
- 时间盒；
- 环境（SQLite/MySQL、单/多 session、并发）；
- 产出 metrics/golden/log。

### D5 Decide

ADR：

- 选择；
- 否决方案及原因；
- 置信度；
- 重新评估触发条件；
- 影响 slice。

### D6 Freeze

冻结：

- 模块边界与依赖方向；
- 事务/可见性契约；
- API/SSE 契约；
- 测试/golden 基线；
- 第一 slice 验收与回滚。

**不确定的部分冻结为“实验门”，不是冻结为事实。**

### D7 Review

每个开发 Loop 后回看假设，偏差写回设计；必要时回 D2/D3。

---

## 2. 证据基线（D1）

### 2.1 结构指标

```text
modules=258
edges=1148
cycles=1
  SCC 54: app.db + app.models.*
service_to_router=0
agent_endpoints=42

router_sql=394
router_commits=254
router_locks=11
service_commits=87
```

关键文件：

```text
app/services/agent_tools.py       4435 行 / 109 函数
app/routers/agent.py              4840 行 / 75 函数
app/services/agent_runtime_v2.py  1599 行 / 29 函数
app/routers/auth.py               3400 行 / 98 函数
```

### 2.2 基础层环的真实边

串行 AST 检查：

- 53 个 model 文件中，**49 个从 `app.db` 只导入 `Base`**；
- `app.db` 在 `init_db()` 内导入大量 models；
- 因此 SCC = `app.db -> models -> app.db`。

这不是“模型互相依赖”，而是 **Base 定义位置错误**。

### 2.3 runtime_v2 结构

顶层函数：

```text
_system_prompt / _tool_schema / _fallback_schema / _available_schemas
_simple_reply / _is_simple_chat / _is_query_only
_attachment_block / _parse_args / _parse_text_tool_calls
_proposal_work_records / _proposal_hazard / _view_image
_validate_output / _is_concurrency_safe / _execute_tool / _run_read_tool / _execute_calls
_stream_message
run  (771–1500，约 730 行，单编排器)
_finish / _from_tool_result / _step_end / _filter_citations
```

`run` 内部包含 setup/上下文、模型流、工具循环、多处提前 `_finish`；不能按行号硬切。

### 2.4 `_create_work_record`

`agent_tools.py` 1863–2685，约 823 行，单函数覆盖：

```text
S1 内容/水印归一化          1863-1917
S2 write-through/多图拆分   1918-1931
S3 类型/表单归一化          1934-1979
S4 实体/类型/日期/部位校验  1980-2031
S5 类型专属准备             2033-2440
   平行检验分支（含 commit）2033-2112
   危大/旁站               2116-2199
   验收询问/合同           2201-2440
S6 必填/辅助字段            2345-2380
S7 表单合同解析/确认        2442-2528
S8 具体记录值/时间          2530-2565
S9 构造 ORM                 2576-2629
S10 add/flush/audit/commit/卡片 2630-2685
```

关键事务证据：**两处 `db.commit()`**（2104 平行检验、2635 工作记录）。

### 2.5 前端页面

```text
pages/agent/index.ts
lines=7650
setData=221
methods≈270
data 定义起点=839
onLoad=1028 / onUnload=1242
recorder 初始化=1804
send=1907
附件发送=2032-2760
review plan=2581-3570
```

现有能力：

- `e2e/` 有微信开发者工具自动化（miniprogram-automator）；
- 页面内有 `enableAgentPerfDebug/readAgentPerfSamples`，可用于 setData/性能采样；
- 221 个 setData 是渲染成本的主要可疑点，但**未测前不能断言是瓶颈**。

### 2.6 生产约束

- 单 MySQL 8.0，无读副本；
- MySQL 默认 REPEATABLE READ；
- `max_connections` 约 151；
- 3 副本 × 2 uvicorn worker = 6 进程；
- 每进程 pool_size=10 + max_overflow=10，理论上限 120，已接近 151；
- SSE 长连接与普通请求共用进程。

---

## 3. 候选架构与反驳（D2/D3）

### 候选 A：技术层横切

```text
controllers/ services/ repositories/
```

**反驳：**

- 现有 service 已经混了接口/事务/SQL；横切只会把一个大文件拆成三个互相调用的大文件；
- 跨域用例会同时改 controller/service/repository，迁移成本高；
- 容易形成“贫血 domain + 事务脚本”。

**结论：否决为全局方案，只作为单个域内部的层命名参考。**

### 候选 B：领域竖切 + 层内职责（推荐）

```text
app/modules/<domain>/
  api.py
  schemas.py
  application.py
  domain.py
  repository.py
  queries.py
  events.py
```

**收益：**

- 一个业务动作的变更集中在一个域；
- 事务边界在 application；
- domain 可纯测；
- repository 可换/可测；
- 与现有 `app/services` 可渐进共存（facade）。

**反驳：**

- 目录迁移大，旧 import 多；
- 过早搬目录会造成“形式模块化”；
- 跨域查询会绕开 repository。

**处置：**

- 先按职责拆文件，成熟一个域再搬目录；
- 旧模块保留 facade；
- 跨域只读走 queries/read model，不跨域写。

**结论：采用。**

### 候选 C：CQRS/Event Sourcing/outbox 全面引入

**收益：** 读写分离、事件可审计、通知可靠。

**反驳：**

- 当前没有读副本/消息中间件；
- 团队/运维复杂度显著上升；
- 事务一致性从“一个 DB 事务”变成“最终一致”，与现有同步 API 语义冲突；
- 不是当前最大瓶颈。

**处置：**

- 只在通知/WebSocket 等副作用上引入 **transactional outbox**（可选、渐进）；
- 不引入全面 CQRS/ES。

**结论：局部采用 outbox 思想，不全局引入。**

### 候选 D：微服务

**反驳：**

- 当前 3 副本、单库、单体部署；拆服务会引入分布式事务/网络故障/可观测性成本；
- 与“先解决混杂”目标无关。

**结论：否决。**

---

## 4. 目标架构与硬规则（D5/D6）

### 4.1 依赖方向

```text
api -> application -> domain
application -> repository -> models/base
queries -> models/base
events -> outbox/repository
```

禁止：

- api -> repository（除 queries）；
- repository -> application；
- domain -> SQLAlchemy/FastAPI/Redis；
- application 在事务内调用 AI/对象存储/微信/WebSocket；
- api 直接返回 ORM 实体。

### 4.2 职责

| 层 | 负责 | 禁止 |
|---|---|---|
| api | DTO、鉴权、状态码、异常映射 | SQL、commit、锁、缓存、通知 |
| application | 用例编排、权限、UoW、after-commit | 拼 SQL、长外部调用 |
| domain | 纯规则/状态机/值对象 | I/O、ORM |
| repository | SQL/ORM/锁/分页 | commit |
| queries | 读模型/复杂列表 | 写 |
| events | outbox/领域事件 | 同步外部调用 |

---

## 5. 事务、读写屏障与可见性契约

### 5.1 UoW

已落地：

- `app/services/unit_of_work.py`；
- `get_db()` 异常 rollback；
- `tests/test_unit_of_work.py` 4 用例。

契约：

```python
async with UnitOfWork(db) as uow:
    ...
    await uow.flush()
    uow.after_commit(side_effect)
    await uow.commit()
```

- 一个命令一个 UoW；
- UoW 唯一 commit 点；
- 未 commit 正常退出 -> rollback；
- 异常 -> rollback；
- commit 失败 -> rollback，after_commit 不执行。

### 5.2 禁止

- 事务内调用模型网关/AI；
- 事务内上传对象存储；
- 事务内发微信/WebSocket；
- 事务内长重试/睡眠；
- router/service 内 `db.commit()`（迁移目标）。

### 5.3 读写屏障

- 同请求：flush 后同 session 可见；identity map 旧对象用 `refresh`/`populate_existing`；
- 跨请求：单主库 commit 后可见；若未来加副本，写后读走主库；
- REPEATABLE READ：事务内快照固定；事务必须短；
- 需要最新读的用例可显式 READ COMMITTED，不全库改隔离级别；
- 读路径默认不加锁；写路径 `FOR UPDATE` 只在 repository，锁顺序固定。

### 5.4 缓存

- commit 后失效，或版本 key；
- 禁止 commit 前失效；
- 缓存回源要能识别旧值窗口；
- 读模型缓存必须有版本/失效测试。

### 5.5 事件/通知

- commit 后发；
- 高可靠场景：同事务写 outbox，worker 投递，消费幂等；
- 禁止先广播再 commit。

### 5.6 幂等/并发

- 命令入口 idempotency key；
- 唯一约束兜底；
- 乐观版本号；
- 死锁重试在 UoW 边界；
- 失败注入测试。

---

## 6. 工作流设计

### W0：Golden 与基线（先做，不改行为）

目标：

- 建立 API golden；
- SSE 事件序列 golden；
- 记录 metrics/测试基线；
- 定义基线失败集合。

内容：

- `scripts/golden.py`（或测试 helper）：固定 seed/用户/项目/时间/ID；
- 模型网关 stub；
- 覆盖：鉴权、创建、查询、错误码、权限拒绝；
- SSE 只断言事件类型/顺序/关键字段，不断言 token 文本。

验收：

- golden 可重复；
- 现有行为差异可解释；
- 基线失败单独列账。

风险：

- golden 太脆（时间/ID）；必须清洗 volatile 字段；
- 不要用 golden 替代语义测试。

### W1：基础层 54 环

方案：

1. 新建 `app/models/base.py`，定义 `Base`；
2. 49 个 model 改 `from app.models.base import Base`；
3. `app/db.py` re-export `Base`（旧 import 不变）；
4. 保留 `init_db` 在 db（先不动启动顺序）。

实验：

- AST 图 cycles 是否 1 -> 0；
- `create_all`/启动/SQLite 测试；
- `app.db.Base is app.models.base.Base`。

反驳：

- 某些 model 可能还导入 db 的其他符号（已扫描：仅 Base；落地前再跑一次 AST）；
- metadata 注册/重复 import；
- `init_db` 仍 db->models，但不再成环。

验收：

```text
cycles=0
service_to_router=0
启动/建表测试通过
```

风险：

- 49 文件机械改动；用脚本 + AST 校验，不手改漏；
- 保留 facade，回滚容易。

### W2：事务/分层试点（task）

为什么不是 work_record：

- task 已有 service 边界、5 个 commit，风险低；
- 有通知副作用，适合验证 after-commit；
- 可先验证 UoW 契约，再上 work_record。

步骤：

1. `create_task` 不 commit，application/UoW 负责；
2. 通知改 after_commit（或 outbox）；
3. router 只调用用例；
4. 回滚/重复请求/通知失败测试；
5. 记录 commit 次数与 p95。

反驳：

- 通知失败不能回滚已提交任务 -> after_commit + 日志/重试；
- 现有调用方可能依赖 commit 后对象 -> flush/refresh；
- 幂等：重复请求是否重复派单 -> idempotency key/唯一约束。

验收：

- task 创建 commit 恰好 1 次；
- 异常 0 写；
- 通知只在 commit 后；
- API golden 不变。

### W3：work_record 竖切

阶段：

1. S1–S4 纯归一化/校验 -> `work_record/command.py` + `rules.py`；
2. S9–S10 构造/写库 -> `repository.py` + `application.py` UoW；
3. S5 类型专属：
   - 平行检验独立 use case（去掉内部 commit）；
   - 危大/旁站/验收逐步搬；
4. S7 表单合同解析抽成独立协作者；
5. 卡片/回复 -> presentation。

第一刀：

- 只抽 S1–S4 纯函数 + 单测；
- 不改 DB/commit；
- 验证输出 DTO 与原 args 等价（golden）。

第二刀：

- S9–S10 进 repository/application；
- 去掉 2635 commit；
- 事务回滚测试。

第三刀：

- 平行检验 2033–2112 独立用例；
- 去掉 2104 commit。

反驳：

- 823 行里大量隐式 args 变异；抽纯函数必须显式输入/输出；
- 验收/旁站依赖上下文与表单合同，不能硬塞 domain；
- 两处 commit 不能同时改；分刀；
- 重复 tool call 可能重复建记录 -> 幂等测试。

### W4：agent_tools 剩余写逻辑

顺序：

1. `_create_hazard` 等较小写工具；
2. `_create_work_record`（W3 后）；
3. proposal/approval/文档类；
4. 最后 registry `TOOLS/dispatch`。

规则：

- 新模块从 `agent_tool_base` import；
- 不反向 import agent_tools；
- registry 暂留，等 handler 多数移出后再搬；
- 每次 import smoke。

### W5：runtime_v2 拆分

顺序：

1. 纯 prompt/schema -> `runtime_prompt.py`；
2. 纯 parse/simple/query -> `runtime_parse.py`；
3. proposals -> `runtime_proposals.py`；
4. execute/validate -> `runtime_execute.py`；
5. stream -> `runtime_stream.py`；
6. `run` 保留编排，内部阶段抽 helper；
7. `_finish/_from_tool_result` 最后。

约束：

- `run` 仍是唯一入口/facade；
- 不改变 SSE 事件顺序；
- 不在事务内等模型；
- 取消/异常路径测试；
- 每步跑 runtime/SSE 测试。

反驳：

- 按行号切会破坏早退/finish；
- 过度拆 pure helpers 会增加参数传递；
- 先抽纯函数，再抽阶段；不做“文件越少越好”。

验收：

- SSE golden 不变；
- `test_agent_runtime_v2/stream/text_tool_calls/visibility` 通过；
- run 逐步降到可维护规模（具体阈值实验后定）。

### W6：前端页面拆分

目标结构：

```text
pages/agent/
  index.ts          # Page 生命周期 + 绑定，薄
  state.ts          # 状态/store/reducer/selector
  stream.ts         # SSE/进度轮询/事件合并
  messages.ts       # 历史/消息 patch
  attachments.ts    # 上传/发送/恢复
  review.ts         # inline review/merge/confirm
  forms.ts          # 表单字段/日期/水印
  voice.ts          # RecorderManager
  render.ts         # setData 批处理/diff/nextTick
```

顺序：

1. voice（自包含）；
2. stream/progress（事件边界清晰）；
3. messages/history；
4. attachments；
5. review；
6. forms；
7. state/render 收口；
8. index 变薄。

约束：

- Page 方法名/WXML 事件绑定不能断；
- 模块不依赖 `this`，通过 host/store 注入；
- setData 批量/路径更新，不整对象替换；
- 保留 e2e 场景与 perf 采样；
- 不改变交互路径。

验收：

- e2e 通过；
- setData 次数/字节基线下降（实验目标，先测）；
- 首屏/交互不退化；
- 页面行数下降但行为不变。

反驳：

- 小程序包体积/TS 编译；
- 闭包/this 绑定；
- setData 路径语义；
- 事件处理器必须仍在 Page 上；
- 先拆 voice 验证模式，再拆大块。

### W7：API golden、全量测试、观测

- golden 覆盖核心 API；
- SSE golden；
- 全量测试基线失败单列；
- 事务/并发/失败注入；
- 观测：commit 次数、after_commit 失败、慢查询、SSE 首 token、setData。

### W8：硬编码、魔法数字、魔法字符串治理

#### 目标

不是“把所有字面量都抽成常量”，而是：

- 有业务含义的值有单一来源；
- 环境相关值走配置；
- 可枚举状态走枚举/目录；
- 重复出现的边界值有命名；
- 变更时不需要全代码搜索替换；
- 不把一次性值过度抽象。

#### 分类

| 类别 | 例子 | 归属 |
|---|---|---|
| 状态/类型 | `draft`、`pending`、`巡视`、`验收` | Python Enum + DB 规范码 |
| 角色/权限 | `task_assign`、`chief_supervisor` | 权限目录/角色目录 |
| 表单/文书码 | `gd_b_214_xunshi` | 表单目录/常量模块 |
| 业务限制 | 9 张照片、50 条候选、16000 字符 | 领域常量（具名） |
| 超时/重试 | `timeout=...`、`retry=...` | 配置/策略对象 |
| 路径/URL | `/pages/work/index` | 前端路由常量/后端导航目录 |
| 字段名/别名 | `work_content`、`section` | 字段规范/表单合同 |
| 环境值 | API base、开关 | `settings`/环境变量 |

#### 规则

1. 新代码禁止在 domain/application 中出现无命名的业务数字/字符串。
2. 同一值出现 2 次以上且有业务含义 -> 具名常量/枚举。
3. 一次性局部值（如 `0`、`1` 循环）不强制常量化。
4. 状态/类型/角色/权限必须有唯一规范码；展示文案单独存。
5. 字段名集中在字段规范/表单合同，不在业务逻辑里散落。
6. 环境/部署相关走配置，不写死。
7. 常量模块按领域分层，不建一个巨大 `constants.py`。
8. 删除字面量前先确认 API/DB/前端契约，不改变外部值。

#### 审计方法

- AST 扫描：数字字面量、字符串字面量、重复字符串；
- 按文件/域统计，人工判定“业务值/局部值/契约值”；
- 建立 `literal_registry`：值、含义、所有者、是否允许出现；
- 变更门禁：新增/修改文件不得新增未登记的业务字面量。

#### 实验门

- 先对 `agent_tools` 与 `agent_runtime_v2` 做字面量清单；
- 选一个域（如 work_record）完成常量/枚举收口；
- 对比改动前后测试/API golden；
- 不以“行数减少”作为成功标准。

#### 反驳

- “全部常量化”会造成抽象泄露/可读性下降 -> 只收口有业务含义/重复值；
- 常量化可能改变外部契约 -> 值不变，只换引用；
- 枚举与 DB 字符串可能漂移 -> 单一规范码 + 迁移校验；
- 常量模块容易变成垃圾场 -> 按域分文件。

### W9：数据库设计统一与 ID 化绑定

#### 目标

- 关联用 ID/FK，不用可重复的名字绑定；
- 稳定业务码可作为唯一业务键，但内部关联用 ID；
- 基础字段、类型、时间、软删、状态、粒度统一；
- 新表从第一天符合规范；
- 旧表按 bounded context 逐表迁移，不做一次性破坏式改库。

#### 当前证据（ORM 层）

- 75 个模型类、889 个 ORM 列、105 个 FK、28 个 JSON 列；
- `_id` 168、`_name` 12、`_code` 16、`_type` 23、`_json` 30、`_status` 7；
- 10 个类无 `created_at`，41 个类无 `updated_at`；
- 具体字符串绑定/重复：
  - `QualityHazard.officer_user_code/officer_user_name`（人员用 code/name，不是 user_id）；
  - `QualityHazard.responsible_user_code`、`responsible_enterprise_code`；
  - `QualityHazard.related_hazards` 为 Text CSV；
  - `QualityHazard.photo_urls` 为 Text（不是结构化媒体关联）；
  - `KbChunk.source_id` 为 String，`kb_id/project_id` 只是 Integer 无 FK；
  - `WorkRecord.station_project_name` 重复项目名（已有 project_id）；
  - `ProjectMember.role`、`RolePermission.role_key` 用字符串绑定角色；
  - `SzcjExternalCode.record_id` 是 Integer 无 FK，`field_name` 字符串绑定字段；
  - `Document.form_code`/`doc_type` 字符串（模板/类型目录未 ID 化）；
  - `DocumentSignoff.signer_name` 与 `signer_id` 并存（这是合法快照，不是绑定）；
  - `KnowledgeDocument.source_document_ref` 字符串，同时有 `source_document_id` FK（legacy 痕迹）。

#### 判定规则：什么必须 ID 化

| 场景 | 处理 |
|---|---|
| 指向本地实体（用户/项目/企业/文书/隐患） | 加 `*_id` FK；名字只做快照 |
| 稳定唯一业务码（角色 key、表单 code） | 可保留 code 作为业务键，但本地关联加 id |
| 外部系统编码（平台码、外部企业码） | 保留 external_code，解析后加本地 id（可空） |
| 多态引用（source_type + source_id） | 拆成明确的 nullable FK 或关联表 |
| CSV/逗号串引用 | 建关联表（如 hazard_relations） |
| JSON 中的关联 | 只保留纯 payload；可查询/可连接的字段提列 |
| 展示快照（签名人姓名、归档文档名） | 保留快照，不用于 join |

#### 基础字段规范（目标）

- `id`：新表 BIGINT；旧表 Integer 作为 legacy，按表迁移；
- `created_at` / `updated_at`：`DATETIME(6)`，服务端默认，UTC 或明确时区；
- `deleted_at`：统一软删；`is_deleted` 仅兼容期保留；
- `project_id`：项目级表 NOT NULL + FK + index；全局表不硬塞；
- `created_by` / `updated_by`：FK users（替代 creator_id/uploader_id/author_id 混用）；
- `status`：规范码 + Python Enum；展示文案不落库为键；
- 金额 `DECIMAL(18,2)`；数量 `DECIMAL(18,3)` + 单位列；
- 日期 `DATE`；时间点 `DATETIME(6)`；布尔 `TINYINT(1)`；
- JSON 仅存非关系 payload；高频查询字段提列；
- 命名：表复数 snake；列 snake；`*_id` 是 FK；`*_code` 是业务/外部码；`*_name` 是快照。

#### 约束/索引

- 每个 FK 有索引；
- 业务唯一键：`(project_id, code)`、`(document_id, revision, slot)` 等；
- 外键 `ON DELETE` 明确（RESTRICT/CASCADE/SET NULL）；
- 幂等键唯一；
- 软删表唯一索引需包含 deleted_at 或使用可空唯一策略；
- 禁止用“名字”做唯一键，除非它是不可变业务码。

#### 粒度统一

- 文书/版本/签章/附件/行项目分开，不塞 JSON/Text；
- 隐患与照片、关联隐患、整改通知建立关联表；
- 记录与生成文书用 FK，不用 `doc_name` 反查；
- 审计日志独立，不混业务表；
- 项目/企业/人员快照与实时实体分离。

#### 迁移协议（expand/contract）

1. **盘点**：ORM + 真实 MySQL `information_schema` 对照；
2. **分类**：identity/FK/business key/snapshot/payload/derived；
3. **新列**：先加 nullable 新列/索引（在线 DDL）；
4. **回填**：分批、幂等、可重跑；
5. **双写**：旧列+新列并行；
6. **双读/影子读**：对比新旧结果，记录差异；
7. **切读**：按域开关；
8. **停旧写**：观察一个发布周期；
9. **加约束**：数据干净后再加 FK/UNIQUE/NOT NULL；
10. **删旧列**：最后一步，单独发布，保留备份。

禁止：

- 一次发布同时改列名/类型/约束/代码；
- 无备份的破坏式 DDL；
- 在业务高峰期做全表回填；
- 用名字回填 ID 而不处理重名/歧义。

#### 实验门

- W9-A：ORM/MySQL schema 差异清单 + 字符串绑定清单；
- W9-B：选 `QualityHazard` 做首个 bounded context：
  - 人员 code/name -> user_id（加列/回填/双写/切读）；
  - responsible enterprise code -> enterprise_id（若本地有企业表）；
  - related_hazards CSV -> hazard_relations 表；
  - photo_urls Text -> media/attachment 关联（若已有表）；
  - 时间/状态/基础字段统一；
- W9-C：`ProjectMember.role`/`RolePermission.role_key` -> role_id 或明确“稳定业务码”例外；
- W9-D：新表规范门禁。

#### 反驳

- “所有 name 都删”错：审计快照需要 name；只禁止用 name 做关联键；
- “所有 code 都换 id”过激：稳定唯一业务码可保留，但关联仍用 id；
- “全部 BIGINT”有迁移成本：新表 BIGINT，旧表按优先级迁移，legacy 登记；
- “JSON 全拆表”过度：只拆可查询/可连接/有约束的字段；
- “时间统一 UTC”可能改变展示/历史语义：先审计现有时间来源，再定；
- “一次全库迁移”不可回滚：按 bounded context expand/contract。

#### 验收/门禁

- 新增字符串绑定 = 0；
- 新增缺 `created_at/updated_at` 的表 = 0；
- 新表规范符合清单；
- 迁移域 orphan/FK/唯一键检查通过；
- 双读差异在阈值内；
- API golden 不变；
- 回滚脚本可用。

---

## 7. 开发 Loop（I0–I7）

### I0 Preflight

- git 状态；
- 当前 metrics/golden；
- 目标代码调用面/测试面；
- 影响表；
- 回滚点。

### I1 Slice Contract

- 一个行为目标；
- 不改什么；
- 事务边界；
- 可见性假设；
- 验收测试；
- 回滚。

### I2 Test/Golden First

- 目标测试；
- API/SSE golden；
- 事务/并发/失败注入；
- 前端 e2e/采样。

### I3 Move-only

- 一次一个职责；
- facade；
- 不改 SQL/响应/SSE 顺序；
- 不顺手优化。

### I4 Verify

- 目标 + 回归；
- metrics；
- golden；
- 事务/并发；
- 前端 e2e；
- 性能仅在基线可比时比较。

### I5 Adversarial Review

- 失败一半；
- 并发；
- commit 前副作用；
- 缓存旧值；
- 取消/超时；
- 权限/隔离；
- 旧 import。

### I6 Deploy/Observe

- 逐副本重启；
- health；
- 错误率/延迟/日志；
- 异常回滚。

### I7 Retro/Adapt

- 实际 vs 预期；
- 更新设计；
- 调整下一 slice；
- 假设被推翻则回设计 Loop。

---

## 8. 切片顺序与门禁

### Phase 0：基线与盘点

- W0 golden/metrics；
- W8-A 字面量清单（不改代码）；
- W9-A ORM/MySQL schema 差异 + 字符串绑定清单（不改库）。

门禁：golden 可重复，基线失败列账；清单可复查。

### Phase 1：基础层

- W1 Base 抽取。

门禁：cycles=0；启动/建表；旧 import 不变。

### Phase 2：事务试点

- W2 task UoW + after-commit。

门禁：commit=1/异常0写/通知后置；API golden。

### Phase 3：work_record 竖切

- W3 三刀。

门禁：纯函数等价、UoW、平行检验独立、回滚/幂等测试。

### Phase 3.5：数据库首个 bounded context + 常量收口

- W9-B `QualityHazard`：人员/企业 code -> id、CSV -> 关联表、基础字段统一；
- W8 work_record / quality_hazard 常量/枚举收口。

门禁：双写/双读差异、orphan/FK 检查、API golden、回滚脚本。

### Phase 4：tools 剩余

- W4 小写工具 -> `_create_work_record` -> proposals -> registry。

门禁：agent_tools 行数下降；import smoke；tool/schema 测试。

### Phase 5：runtime

- W5 纯函数 -> 阶段 -> run。

门禁：SSE golden；runtime 测试；run 规模下降。

### Phase 6：前端

- W6 voice -> stream -> messages -> attachments -> review -> forms -> state/render -> index。

门禁：e2e；setData/性能基线；交互不变。

### Phase 7：收口

- W7 全量/golden/观测/性能实验；
- W9-C 角色绑定/剩余表；
- W8 全域字面量门禁；
- 新表规范门禁。

---

## 9. 性能假设与实验

| 编号 | 假设 | 反驳 | 实验 | 指标 | Kill |
|---|---|---|---|---|---|
| H1 | 慢请求主要是 N+1 | 可能是模型/SSE 首 token | SQL 计数 + EXPLAIN | 查询数/p95 | 查询降 p95 不降 |
| H2 | 批量/read model 降延迟 | 一致性复杂 | 单端点 IN/join | 查询数/p95 | 语义变/无改善 |
| H3 | 版本缓存降热点读 | commit 前失效回填 | commit 后失效/版本 key | 命中率/旧值窗口 | 可见性 bug |
| H4 | CPU 阻塞事件循环 | 线程池竞争 | to_thread/进程池 | loop lag/p95 | lag/内存恶化 |
| H5 | setData 是前端瓶颈 | 网络/渲染树 | 模块化+批量 diff | setData 次数/字节/交互 | 体验退化 |
| H6 | runtime 阶段拆分降首 token | 拆碎调度开销 | 抽纯函数测 SSE | 首 token/顺序 | 首 token 退化 |
| H7 | 连接池/worker 调优提吞吐 | 打爆 MySQL | 压测连接占用 | 连接/等待/错误 | 连接错误上升 |

原则：先测后改；没有基线不宣称优化；不以平均掩盖 p95。

---

## 10. 风险登记与预演

| 风险 | 触发 | 影响 | 缓解 |
|---|---|---|---|
| Base 抽取漏改 | 49 文件机械替换 | 启动失败/表缺失 | AST 校验 + 启动/建表测试 + facade |
| UoW 与旧 commit 混用 | 迁移中 service 仍 commit | 原子性破坏 | 单域迁移；测试 commit 次数；禁止嵌套 |
| after_commit 失败 | 通知/缓存异常 | 已提交但副作用丢 | 日志/重试/outbox；不回滚 |
| 缓存旧值 | commit 前失效 | 读到旧数据 | commit 后失效/版本 key/测试 |
| 锁顺序死锁 | 多行 FOR UPDATE | 请求失败 | 固定顺序/短事务/重试 |
| SSE 顺序变化 | runtime 拆分 | 前端乱序/丢事件 | SSE golden；保留 run 编排 |
| 前端 this/绑定断 | 拆模块 | 事件失效 | host 注入；e2e；方法名保留 |
| setData 过大 | 整对象替换 | 卡顿/丢帧 | 路径更新/批量/diff；采样 |
| golden 太脆 | 时间/ID | 误报 | 清洗 volatile；固定 seed |
| 全量测试基线漂移 | 既有失败 | 掩盖新失败 | 基线失败单列；新增失败阻断 |

---

## 11. 设计 Loop 执行记录

### D0 Frame

目标：拆混杂、立事务/可见性契约、清剩余结构债；不改变外部 API/SSE/交互语义。

### D1 Evidence

已完成：

- metrics/事务计数；
- 49/53 models 仅导入 Base；
- runtime 顶层结构与 run 范围；
- `_create_work_record` 阶段与两处 commit；
- 前端 7650 行/221 setData/270 方法；
- 测试清单与基线失败；
- 生产单库/连接池约束；
- 数据库：75 个模型类/889 列/105 FK/28 JSON；`_id` 168、`_name` 12、`_code` 16、`_type` 23、`_status` 7；10 类无 `created_at`、41 类无 `updated_at`；74 类无软删字段；
- 字符串绑定：QualityHazard 人员/企业 code、related_hazards CSV、KbChunk.source_id、WorkRecord.station_project_name、ProjectMember.role、SzcjExternalCode.record_id/field_name；
- 硬编码样本：照片 9、候选 50、详情 16000、文本 4000/8000、页面 URL、状态/角色字符串。

### D2 Diverge

候选 A/B/C/D 已列；结论 B（领域竖切）+ 局部 outbox。

### D3 Refute

已在各工作流列出反驳；高风险项：

- Base 漏改；
- UoW 嵌套 commit；
- work_record 隐式 args 变异；
- runtime SSE 顺序；
- 前端 this/setData；
- golden 脆性；
- “所有 name 都换 id”会破坏审计快照；
- “所有硬编码都常量化”会过度抽象；
- 一次性 schema 迁移不可回滚。

### D4 Experiment

已完成/待做：

- 已完成：UoW 单测；Base 符号扫描；metrics；前端结构扫描；ORM 列表/字段统计。
- 待做（开发前）：
  1. W8-A 字面量清单（agent_tools/runtime_v2/前端）；
  2. W9-A ORM vs MySQL `information_schema` 差异 + 字符串绑定清单；
  3. Base 抽取 AST/启动实验（W1）；
  4. task UoW 试点（W2）；
  5. work_record 纯函数等价实验（W3 第一刀）；
  6. QualityHazard schema 迁移实验（W9-B）；
  7. runtime SSE golden（W5 前）；
  8. 前端 setData 基线（W6 前）。

### D5 Decide

- 采用领域竖切 + UoW + repository；
- 不采用微服务/全面 CQRS；
- Base 先抽；
- task 先做事务试点；
- work_record 分三刀；
- runtime 先纯函数后阶段；
- 前端 store+controller+render；
- golden 先行；
- 关联用 ID/FK；稳定唯一业务码可保留，但本地关联加 id；
- name 只做快照/展示，不做 join key；
- 新表按 W9 规范；旧表 expand/contract 逐域迁移；
- 硬编码只收口有业务含义/重复/契约值，不做全量常量化。

### D6 Freeze

冻结：

- 分层/依赖方向；
- 事务/可见性契约；
- W0/W1/W2 的验收与回滚；
- W3–W6 的边界与实验门（细节待实验）；
- W9 基础字段/命名/ID 绑定规则；
- W8 字面量分类与门禁原则。

不冻结：

- 具体文件命名；
- work_record 类型专属逻辑的最终归属；
- runtime run 的最终行数；
- 前端模块的最终文件数；
- 旧表 BIGINT/时间/软删的具体迁移批次；
- 稳定业务码的例外清单（需逐项 ADR）。

**开发 Loop 可以从 W0/W1 开始；W2 以后按实验门逐步解锁。**

---

## 12. 现在不做什么

- 不一次性改 254 个 router commit；
- 不先搬目录再想职责；
- 不在没有 golden 时改 API；
- 不在没有 setData 基线时大拆前端；
- 不把 runtime 按行号切碎；
- 不在事务内调用模型/微信/对象存储；
- 不用 SQLite 结果推断 MySQL 并发；
- 不把“能跑”当“语义正确”；
- 不把“所有 name 都换 id”（审计快照要保留）；
- 不把“所有字面量都常量化”（避免过度抽象）；
- 不做一次性破坏式 schema 迁移；
- 不用名字回填 ID 而不处理重名/歧义。

---

## 13. 下一步（开发 Loop I0）

1. 建 API golden/SSE golden 基线（W0）；
2. 跑全量测试，记录基线失败集合；
3. W8-A：agent_tools/runtime_v2/前端字面量清单；
4. W9-A：ORM vs MySQL `information_schema` 差异 + 字符串绑定清单；
5. 做 W1 Base 抽取实验（AST cycles + 启动/建表）；
6. 通过后提交第一个 move-only slice；
7. 再进 W2 task UoW 试点。

W8/W9 的**盘点**先于任何 schema/常量改动；旧表迁移按 bounded context 逐域进行，不做全库一次性改。

设计定稿后不再加并行智能体；每一步串行、可回滚、有证据。
