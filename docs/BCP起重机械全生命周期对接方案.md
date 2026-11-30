# BCP 起重机械全生命周期对接方案（crane-lifecycle · V1.0）

> 生成：2026-11-25。**状态：方案阶段（未落地代码）**。
> 依据：《BCP SCENE DEVELOPER GUIDE · ACTION-CENTRIC VIEW》（场景标识 `crane-lifecycle` · V1.0）
> + 《穗建通生产上线手册》（既有 SSO/待办/数据采集体系）。
> 范围：cloud-backend 新增 BCP 对接层；管理端/小程序/szjt-h5 仅消费本地只读副本，不直连 BCP。

## 一、定位与角色边界

### 1.1 这是与穗建通 SSO 独立的第三套对接体系

| 体系 | 凭证 | 通道 | 本地文件 |
|---|---|---|---|
| 穗建通框架 SSO/待办 | AppKey/AppSecret/windowsId + CheckSum | 框架 API + 待办中心 | `szjt_sso_client.py` |
| 穗建通数据采集 | client_id/secret + appCode（OAuth2） | 租户网关 `/tenantgz/e-api/**` | `szcj_push_client.py` |
| **BCP 起重机械场景（本方案）** | app_id/app_key + webhook secret | 动作 API + webhook 事件投递 | **待新增** |

三套凭证严格分离，新增配置段 `BCP_*`，不与 `SZJT_*` / `SZCJ_*` / `WECHAT_*` 混用。

### 1.2 监理通 = `supervisor`（监理单位）角色

文档 §2 角色矩阵中，监理单位是**唯一**符合监理通业务身份的角色。权限边界：

- **可触发动作（P）：3 项** —— `device.base_accept`、`device.accept`、`doc.return`
- **可订阅事件（S）：15 项** —— `device.filed` 至 `doc.effective`
- **不可触发**：产权备案（`owner`/`regulator`）、进场查验/使用登记（`user`）、
  安装告知/安拆作业/附着/拆卸（`installer`）、检验（`inspector`）；
  这些动作由对应参与方在平台侧发起，监理通**只接收事件更新只读副本**。
- `employer`（建设单位）纯订阅无触发；`system` 自动边不对外暴露。

> 关键含义：监理通**不能**代替其他角色发起流转（例如不能自己把设备状态从 S6 推到 S7）。
> 本地若出现「监理发起安装告知」的需求，属于产品越界，应引导用户在平台侧操作。

### 1.3 两条不可破的架构约束

1. **状态权威在平台 FSM**。所有流转只能调
   `POST /bcp/open/crane-lifecycle/actions/{action_code}`；本地不直接发事件信封，
   也不得根据收到的事件在本地推断/改写权威状态。事件仅作为刷新本地只读副本的触发器。
2. **事件只能经平台 EventDispatcher 消费**。禁止直连原始 topic；
   消费端必须按 `event_id` 幂等去重，并按「订阅 ∩ 授权域（`scope.project_id`）」过滤。

## 二、动作触发映射（监理通 P：3 项）

调用统一入口：

```
POST {bcp_base}/bcp/open/crane-lifecycle/actions/{action_code}
{
  "biz_key": "<设备备案编号/单据编号>",
  "client_request_id": "<调用方幂等键>",
  "payload": { /* 业务载荷 → context_patch */ }
}

成功：{ "success": true, "from_status": "S7", "to_status": "S8" }
拒绝：{ "success": false, "reject_reason": "规则编号…" }  ← 按编号补正后重提
```

| 动作码 | 触发场景（本地） | 迁移 | 表单/前置 | 平台派生的事件 |
|---|---|---|---|---|
| `device.base_accept` | 监理完成「基础验收」审批（含危大升级签认） | S2→S3 | GDAQ2090104；危大 `R-SIG-02`（企业技术负责人验收 + 总监签名） | `device.base_ok` |
| `device.accept` | 「安装联合验收表」五方会签齐套（监理槽位：专监 + 总监 + 项目章） | S7→S8 | GDAQ2090105；`R-SIG-01`（五方 21 槽位） | `device.accepted` |
| `doc.return` | 监理审核级角色退回重报 | SIGNING→DRAFT | — | `doc.returned` |

### 2.1 触发侧设计要点

- **幂等键**：`client_request_id` 建议 `<action_code>:<本地单据id>:<revision>`，
  保证同一版本重提不会重复迁移；平台拒绝后补正重提需换 revision。
- **前置守卫**：本地审批流未完成（槽位不齐 / 危大升级未签）时**不得**调用动作 API；
  平台守卫会返回 `reject_reason` 规则编号，需映射成用户可读提示（参考 `R-SIG-01/02`）。
- **调用时机与失败处理**：动作 API 是跨系统写操作，必须**同步等待结果**并落本地
  `<动作调用记录>`（biz_key / action_code / client_request_id / 结果 / reject_reason）；
  网络失败可重试（同一 `client_request_id`），业务拒绝不重试，直接提示补正。
  禁止 fire-and-forget（与待办推送不同——待办可丢可重推，状态迁移不可丢）。
- **会签槽位争议**：文档 §1.3 称 `doc.sign` 由「槽位待签人所属角色」触发，但 §2 矩阵
  将 supervisor 的 `doc.sign` 标为 `—`。需向平台确认：监理在五方验收表中的签认
  是随 `device.accept` 的 payload 一次性提交，还是需单独调 `doc.sign`。
  **本方案先按「随 device.accept payload 提交」设计**，待确认后调整。

## 三、事件订阅映射（监理通 S：15 项）

统一 topic：`crane-lifecycle.lifecycle.status.changed`。事件信封关键字段：

```
event_id（幂等键）/ topic / scene_code / scene_version / scope.project_id /
payload{biz_key, event, from_state, to_state, lifecycle_seq} / occurred_at /
tenant_id / trace_id / seq
```

| # | 事件码 | 迁移 | 对监理通的业务意义 |
|---|---|---|---|
| 1 | `device.filed` | S0→S1 | 设备已备案 → 可进入进场查验环节 |
| 2 | `device.on_site` | S1→S2 | 已进场 → 准备基础验收（30305 检查） |
| 3 | `device.base_ok` | S2→S3 | 基础验收合格（本地 `device.base_accept` 结果回执） |
| 4 | `install.notified` | S3→S4 | 安装告知受理 → 监理可审查告知/方案 |
| 5 | `install.started` | S4→S5 | 安拆作业开始 → 触发监理安拆巡视（GDAQ30305） |
| 6 | `install.self_checked` | S5→S6 | 安装自检完成 → 准备检验 |
| 7 | `device.inspected` | S6→S7 | 检验合格 → 准备五方联合验收 |
| 8 | `device.accepted` | S7→S8 | 五方验收合格 → 本地验收状态回执 |
| 9 | `use.registered` | S8→S9 | 使用登记核发 → 进入运行期 |
| 10 | `attach.started` | S9→S10 | 附着/加节开始 → 监理巡视 |
| 11 | `attach.accepted` | S10→S9 | 附着验收合格 → 循环回 S9 |
| 12 | `dismantle.notified` | S9→S11 | 拆卸告知受理 → 监理拆卸检查准备 |
| 13 | `dismantle.completed` | S11→S12 | 拆卸完成 → 设备退场 |
| 14 | `device.scrapped` | S1/S9→S14 | 报废 → 设备生命周期终结 |
| 15 | `doc.effective` | SIGNING→EFFECTIVE | 单据生效 → 本地表单状态同步 |

> 说明：事件 3/8 是本地发起动作的平台回执，其余 13 项是其他参与方动作的通知。
> 监理通不订阅 `use.deregistered` / `device.recycled`（按 §2 矩阵 supervisor 行不含这两项）。

## 四、webhook 接收端设计

### 4.1 端点与投递约定

```
POST /api/bcp/webhook/crane-lifecycle     （免登录，靠签名鉴权）
Content-Type: application/json

X-BCP-Event-Id: 9f3c…                       // 幂等键
X-BCP-Topic: crane-lifecycle.lifecycle.status.changed
X-BCP-Scene: crane-lifecycle
X-BCP-Timestamp: 1785976650050
X-BCP-Signature: hex(HmacSHA256(secret, timestamp + "." + body))
                                            // 对原始 UTF-8 body 字节计算
```

实现要点：

1. **取原始 body**（不能用解析后重新序列化的 JSON），按 `timestamp + "." + raw_body`
   做 HMAC-SHA256，与 `X-BCP-Signature` 用 `hmac.compare_digest` 恒定时间比对。
2. **时间戳防重放**：拒绝超出合理窗口的请求（建议 ±5 分钟，待平台确认口径；
   文档未给窗口值，本方案取保守值并做成配置项）。
3. **响应**：验签通过 + 成功落库 → 2xx；否则非 2xx，平台会退避重试；
   连续失败进入补偿重放（凭 `event_id` 对账）——因此**幂等必须做在落库层**。
4. **幂等**：`event_id` 唯一索引；重复投递直接返回 2xx（不重复写副本、不重复触发业务逻辑）。
5. **授权域过滤**：`scope.project_id` 映射到本地项目；未映射/无授权的项目事件
   直接丢弃并返回 2xx（不是错误——平台按「订阅 ∩ 授权域」投递，本地再兜底校验）。

### 4.2 事件处理流水线（同步落库 + 异步副作用）

```
验签 → 时间戳窗口 → event_id 去重 → 项目域映射/校验
  → 写 event_receipt（唯一键 event_id，含完整 payload 原文，便于对账重放）
  → 更新只读副本（设备生命周期镜像表 / 单据状态镜像）
  → [可选] 异步副作用：本地待办/通知（复用 szjt_todo_hook 的 fire-and-forget 模式）
```

**铁律**：副作用失败不能回滚事件接收（否则平台重放会导致重复通知）；
`event_receipt` 先落库，副作用失败只记 warning 日志，靠对账补偿。

### 4.3 只读副本数据模型（建议）

| 表 | 用途 | 关键字段 |
|---|---|---|
| `bcp_event_receipt` | 事件幂等 + 对账 | `event_id` (PK) / topic / scene_code / project_id / biz_key / payload(JSON) / occurred_at / received_at / seq |
| `bcp_crane_device` | 设备生命周期只读镜像 | `biz_key` (备案编号) / project_id / current_state / from_state / lifecycle_seq / last_event / updated_at |
| `bcp_crane_doc` | 单据状态只读镜像 | `biz_key` (单据编号) / project_id / doc_state / updated_at |

本地业务表（如审批记录/验收记录）**不因事件改写状态**；只通过只读视图关联展示
「平台权威状态」，避免双写冲突。

## 五、动作触发客户端设计

新增 `cloud-backend/app/services/bcp_action_client.py`（范式参照 `szcj_push_client.py`）：

- 配置闸门：`BCP_APP_ID` / `BCP_APP_KEY` / `BCP_API_BASE` 任一缺失 → 明确抛错，
  不静默空跑（与既有三套客户端同口径）。
- 请求头：文档未明示动作 API 的鉴权头格式（webhook 侧给了 HMAC 验签），
  **待平台确认**：推测为 `X-BCP-App-Id` + `X-BCP-Signature` 或 Bearer；
  方案先按「可注入 header 模板」设计，确认后定死。
- 响应处理：`success=true` → 记录 from/to status；`success=false` → 按 `reject_reason`
  规则编号映射用户提示（如 `R-SIG-01` → 「五方会签槽位未齐」），不重试。
- 重试：仅网络错误/5xx/429 退避重试（同一 `client_request_id` 幂等）；业务拒绝不重试。

## 六、配置与环境（建议）

```ini
# BCP crane-lifecycle 场景（与 SZJT_* / SZCJ_* 独立）
BCP_API_BASE=<平台确认>
BCP_APP_ID=<平台注册下发>
BCP_APP_KEY=<平台注册下发>
BCP_WEBHOOK_SECRET=<webhook 验签密钥，待确认是否等于 app_key>
BCP_SIGNATURE_WINDOW_SECONDS=300
BCP_PROJECT_CODES={"本地项目id":"平台 project_id"}
```

`BCP_PROJECT_CODES` 与既有 `SZCJ_PROJECT_CODES` 同构（本地 id → 平台编码），
用于事件的授权域映射与动作的 `scope` 回填。

## 七、安全与幂等口径

| 项 | 口径 | 依据 |
|---|---|---|
| 事件鉴权 | HMAC-SHA256(timestamp + "." + raw_body)，恒定时间比对 | §4.1 |
| 重放防护 | timestamp 窗口 + event_id 唯一索引 | §4.1/§1.4 |
| 状态权威 | 平台 FSM；本地只维护只读副本 | §4 守则 |
| 事件幂等 | event_id 全局唯一，消费端去重；重复投递返 2xx | §1.2/§1.4 |
| 动作幂等 | client_request_id 幂等键 | §1.1 |
| 授权域 | scope.project_id 服务端回填，按「订阅 ∩ 授权域」过滤 | §1.4 |
| 失败补偿 | 非 2xx/超时平台退避重试；连续失败补偿重放，凭 event_id 对账 | §4 ② |
| 凭证隔离 | BCP_* 独立，不复用 SZJT_*/SZCJ_* | 本方案 1.1 |

## 八、待平台确认的问题（阻塞落地）

1. **动作 API 鉴权头格式**：`X-BCP-App-Id`/`X-BCP-Signature` vs Bearer？（§4 只给了 webhook 验签）
2. **webhook 验签密钥**：`app_key` 还是独立 `webhook secret`？
3. **timestamp 容差**：文档未给，本方案暂定 ±5 分钟。
4. **`doc.sign` 槽位归属**：supervisor 在 §2 矩阵标 `—`，但 §1.3 称由槽位所属角色触发
   ——监理签认是否随 `device.accept` payload 提交？
5. **项目坐标映射**：`scope.project_id` 的实际值格式（数字/字符串编码）与本地映射来源。
6. **事件顺序**：`seq`/`lifecycle_seq` 是否保证单调递增？乱序到达时副本更新策略
   （按 seq 弃旧 或 按 occurred_at）——需在拿到平台样例后定。
7. **webhook 地址注册**：企业系统注册 app_id/app_key 时登记 HTTPS 回调地址，
   需平台开放联调环境；本地 nginx/ssl 证书目录仍是空挂载（既有上线硬前提）。
8. **场景角色开通**：BCP 场景 × supervisor 角色是否需单独申请（类似 SZCJ 场景角色勾选）？

## 九、仅数据对接（最小落地方案）

若只要求「拿到 BCP 的数据」，不做动作触发/业务协同，则范围是**只实现 webhook 接收端**。
注意：BCP 文档**没有提供查询/批量拉取接口**，对外数据入口只有事件投递（§4），
因此下面方案就是数据对接的全部可行形态。

### 9.1 最小实现清单

| # | 项 | 说明 |
|---|---|---|
| 1 | `POST /api/bcp/webhook/crane-lifecycle` | 免登录，靠签名鉴权 |
| 2 | 验签 | `HMAC-SHA256(secret, timestamp + "." + raw_body)`，对**原始** body 字节算，`hmac.compare_digest` 恒定时间比对 |
| 3 | 时间戳窗口 | ±300 秒（可配置），防重放 |
| 4 | `event_id` 幂等 | 唯一索引，重复投递直接返 2xx，不重复落库 |
| 5 | 项目域兜底 | `scope.project_id` 经 `BCP_PROJECT_CODES` 映射本地项目；未映射/未授权丢弃返 2xx |
| 6 | 落库 | `bcp_event_receipt`（事件原文，对账）+ `bcp_crane_device`（设备状态只读镜像，按 `seq`/`lifecycle_seq` 弃旧） |
| 7 | 配置 | 只需 `BCP_WEBHOOK_SECRET` + `BCP_PROJECT_CODES`；不做动作则**不需要** app_id/app_key/API_BASE |
| 8 | 测试 | 正确签名/错签/过期时间戳/重复 event_id/未映射项目/乱序 seq 六类 |

### 9.2 能拿到什么 / 拿不到什么（必须对齐预期）

- ✅ **能拿到**：设备生命周期**状态流**——`biz_key`（备案编号）、`event`、
  `from_state`/`to_state`、`lifecycle_seq`、`scope.project_id`、`occurred_at`。
  足以在本地展示「某台设备现在走到哪一步」。
- ❌ **拿不到**：设备台账全量主档、表单内容（GDAQ2090105 等 22 项表单是平台
  `platform:form/...@1` 资产，事件里只有状态令牌，不带表单明细）、附件/检验报告正文。
- 若业务确实需要设备主档或表单明细做本地展示，**必须向平台另要查询 API**，
  或约定扩展事件 payload 字段——这是落地前必须问清的前提（见 §8 末段「待平台确认的问题」）。

### 9.3 绕不开的前置条件

1. 平台侧注册应用、开通 `supervisor` 角色的事件订阅、登记 HTTPS webhook 回调地址
   （§4 ①）。**没开通则一个事件都收不到**，代码写得再好也没数据。
2. 服务器 `nginx/ssl/` 证书目录当前是空挂载（既有上线硬前提）——服务窗/外部回调均需 HTTPS。
3. 本地 `BCP_PROJECT_CODES` 映射必须先配好，否则收到事件也只能丢弃。

### 9.4 与完整方案的差异

| 维度 | 完整方案 | 仅数据对接 |
|---|---|---|
| 动作触发客户端 | 需要（3 个动作 + 会签映射） | **不需要** |
| webhook 接收端 | 需要 | 需要（唯一核心） |
| 本地业务状态改写 | 只读副本 | 只读副本（相同） |
| 配置项 | 5 项 | 2 项 |
| 前置平台工作 | 应用注册 + 角色开通 + 场景授权 | 应用注册 + 订阅开通 + 回调地址 |
| 工程量 | 约 1 个客户端 + 1 端点 + 2 表 + 协同逻辑 | 约 1 端点 + 2 表 + 六类测试 |

## 十、现状摸底与缺口（cloud-backend 代码实证）

> 2026-11-25 由 explore 子代理全量检索 `app/**` 得出；路径均相对 `D:\rokid\rokid\cloud-backend`。

### 10.1 速览判定

| 能力域 | 判定 | 对数据对接的影响 |
|---|---|---|
| 起重机械全生命周期模型/路由/服务 | **完全没有** | 只读镜像表必须新建 |
| 测量设备检定台账 `MeasureDevice` | 部分有（`models/equipment.py:16-35`） | **不可当施工设备台账**——它只记检定日期/临期，且 `routers/equipment.py:67-71,80` 仅按 `user_id` 归属，未走项目域 |
| GDAQ30305 起重安拆监理检查表 | **已有可复用**（`form_registry.py:92`、`provform_schema.py:711-756`、`form_renderer.py:2414`） | 本地已有「安拆检查」业务载体，但只覆盖动作 `install.start/attach.start/dismantle.complete` 的监理侧留痕，不是 BCP 设备主档 |
| provform/表单引擎/签认槽位 | **已有可复用**（`form_contracts.py`、`document_signoff.py`、`routers/signature.py`） | 五方 21 槽位会签**完全没有**：schema `provform_schema.py:749-755` 声明 5 角色但 `document_signoffs.py:20,56-57` 运行时只映射 2 槽位（supervisor/chief）→ 动作 `device.accept` 落地受阻 |
| 入站 webhook / HMAC / event_id 落库去重 | **完全没有**（`app/main.py:205-330` 无端点，`config.py:179-217` 无 `BCP_*`，`webhook\|X-BCP\|event_receipt` 零命中） | **全部新建**——仅数据对接的唯一核心工作量 |
| 多项目授权域与权限合成 | **已有可复用**（`auth.py:298-412`、`permissions.py`、`project.py:208-249`） | `scope.project_id` 过滤直接套 `project_scope_id/can_read_project`；映射模板 = `szcj_push.py:316-345` + `szcj_push_client.py:141-145` 的 `SZCJ_PROJECT_CODES` 模式 |
| `supervisor` 单一角色 | **完全没有**（`models/user.py:33-42` 仅 7 个项目岗；`config.py:79-84` 明确 `"supervisor"` 非法会被过滤） | 角色映射需定义：建议 BCP supervisor ≈ `chief_supervisor\|deputy_chief\|special_supervisor\|safety_supervisor\|inspector` 岗位并集 |
| 外部客户端写法范式 | **已有可复用**（`szjt_sso_client.py:73-108`、`szcj_push_client.py:96-197`、`szjt_todo_hook.py:1-16`） | 配置闸门 → 签名/令牌 → 重试 → 结果类型 → 项目编码映射 → 挂接点，照搬即可 |
| 测试布局 | **已有可复用**（扁平 `tests/test_*.py` + `run_regression.py` 逐文件独立进程） | 无 `test_bcp*`/`test_webhook*`；需补验签/重放窗口/event_id 去重/项目域丢弃/补偿重放五类用例 |

### 10.2 对「仅数据对接」的具体差距清单

要落地第九章最小方案，需**新建**的部分（无现成可复用）：

1. **模型层（新）**：`bcp_event_receipt` / `bcp_crane_device` 两张表 + 迁移脚本
   （参照 `models/user.py` 的 nullable 自动补列模式，存量库免停机）。
2. **webhook 路由（新）**：`routers/bcp_webhook.py` 注册到 `main.py:205-330`，
   免登录端点 + 原始 body 读取 + HMAC 验签（出站 HMAC 可参考 `sms.py:82-87`，
   恒定时间比对可参考 `routers/auth.py:2511`）。
3. **配置（新）**：`config.py` 增 `BCP_*` 段（与 `SZCJ_*`/`SZJT_*` 严格隔离）。
4. **测试（新）**：`tests/test_bcp_webhook.py` 六类用例（见 §9.1 第 8 项）。

可**直接复用**的部分（无需重写）：

- 项目域过滤：`auth.py:363-393` `project_scope_id/can_read_project`，套在 `scope.project_id`
  映射后的本地项目上。
- 项目编码映射范式：`szcj_push_client.py:141-145` `project_code_for()` 的反向版本
  （平台 id → 本地 id）。
- 外部事件→本地只读副本→可选副作用：副作用若要做待办通知，复用
  `szjt_todo_hook.py:116-133` 的 fire-and-forget（ORM 快照 + `_spawn` 强引用池），
  但**事件落库必须先于副作用**（§4.2 铁律）。
- 客户端范式：若后续开启动作侧，`bcp_action_client.py` 照 `szcj_push_client.py`
  的配置闸门 + 重试 + 结果类型写法；`client_request_id` 同键同参语义可参考
  `collaboration.py:600-624`。

### 10.3 落地前的三个风险点

1. **`MeasureDevice` 误导风险**：本地已有「设备」表但不是施工起重机械台账。
   若产品侧看到「设备台账已存在」而跳过新建只读镜像，会导致事件无处落地、或把
   检定台账误当权威设备主档——必须在方案评审时明确切割。
2. **五方会签能力缺口**：本地签认运行时只支持 2 个槽位（supervisor/chief），
   而 `device.accept` 要求五方 21 槽位（R-SIG-01）。**仅数据对接不受影响**（不触发动作），
   但一旦要开动作侧，这是最大工程量项——要么是平台侧会签后只把结果推给监理通，
   要么本地扩展槽位模型/授权矩阵。需在 §8 待确认问题中一并问平台。
3. **`supervisor` 角色非法**：本地配置明确 `"supervisor"` 不是合法角色 key
   （`config.py:79-84`），做任何角色判断时必须映射到项目岗位并集，不能直接使用 BCP 角色码。

### 10.4 结论（面向决策）

- **仅数据对接是可行的最小闭环**：新建 2 表 + 1 webhook 端点 + 2 配置 + 1 测试文件，
  其余全部复用既有授权域/通知/外部客户端范式，不触碰本地业务状态机。
- **完整协同（含动作触发）目前的硬缺口**是五方 21 槽位会签编排（本地只有 2 槽位），
  建议先做数据对接跑通事件流，再根据平台对 §8 问题的答复决定是否补动作侧。
