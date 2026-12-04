# 监理 Agent 记录填写完整度设计（v1）

日期：2026-12-04
状态：设计稿；验收类型已定位根因并修复（record 503），其他类型待验证
关联：`docs/监理工作记录-权限协作设计-v1.md`、`docs/监理Agent-测试与修复记录-2026-12-04.md`

---

## 1. 问题

用户反馈：材料信息其实足够，但 Agent 生成的工作记录字段没填到位。

实测证据：

1. 提案工具 schema 只有 `record_type/date/section/location/content/problems/treatment`，没有字段模板或 `fields`。
2. 执行端 `_create_imported_record` 只落 `section/location/content/problems/treatment`，**事件里的 `fields` 即使有也不会写库**。
3. 验收模板必填项包括 `acceptance_type`、`section`、`acceptance_content`、`self_check_conclusion`、`supervision_conclusion`、`photo`、`acceptance_participants` 等；模型只写 `content`，所以提交时缺“验收单位及人员、验收结论”。
4. 模型会把附件序号 1/2 当成数据库 id；工具原错误不列可用 id，导致模型让用户重传。

根因不是“模型不聪明”单一原因，而是：

```
字段模板不可见 + fields 没有落库通道 + 模型没有强制覆盖度反馈
```

---

## 2. 设计目标

- 让模型能**按记录类型模板**逐项填字段，而不是只写一段 content。
- 材料优先：先把附件/原话读到榨干，再问用户。
- 不要硬编码“某类型固定填某字段”；模板来自 `record_field_spec` 数据。
- 服务端只做**能力/契约/校验**，不替模型编造值。
- 失败可诊断：缺哪些字段、来自哪个模板、为什么没填。

---

## 3. 设计 v1

### 3.1 字段模板工具

新增只读工具：

```
record_field_template(record_type)
→ { record_type, form, fields: [{key, canonical, label, required, kind, options}], auto_fields, required_ask }
```

- `kind=auto`（项目名称/编号/日期）系统填充，**禁止问用户**。
- `kind=ask` 才是需要从材料或用户补充的字段。
- 模板数据来自 `record_field_spec.FORMS`，不新增硬编码清单。

### 3.2 提案 schema 增加 fields

`proposal_create_work_records.candidates[].fields`：

```json
{
  "acceptance_type": "进场验收",
  "section": "污水管道材料进场",
  "acceptance_participants": "中铁十二局 张三、李四",
  "supervision_conclusion": "合格",
  "acceptance_content": "管材规格/外观/数量核对",
  "self_check_conclusion": "合格",
  "photo": "已拍摄存档"
}
```

### 3.3 执行端落库

`_create_imported_record`：

- `content_json.fields = fields`；
- 同名列（如 `acceptance_participants`、`acceptance_result`、`acceptance_basis`）写入 WorkRecord 列；
- 不覆盖 `record_type/status/project/creator/date` 等系统列。

### 3.4 提示词

- 生成记录前先调用模板；
- 按模板 key/canonical 填 fields；
- auto 字段不问用户；
- 材料读完再问，只问一个最关键项。

---

## 4. 自我反驳

| # | 反驳 | 实测/风险 | 修正 |
|---|---|---|---|
| R1 | 模型会主动调用模板吗？ | 实测不会；仍输出 `fields={}` | 不能只靠提示词；需要评测/工具选择策略 |
| R2 | 空 fields 直接退回能逼模型填？ | 实测模型重复提交相同 proposal，触发重复守卫，甚至循环；N:N 退化 | 回退硬拦截；改为可观测的覆盖度反馈 |
| R3 | 模板 required 包含 auto 字段，模型会追问项目名 | 实测追问“工程项目名称/编号” | 模板回复区分 auto/ask；提示词禁止问 auto |
| R4 | 模板太长，模型只看 reply 不看 data | 工具结果 JSON 含 data，但模型可能只用 reply | reply 内嵌字段清单；错误里也给模板 |
| R5 | 强制所有必填会卡住真实缺项 | 材料确实缺时模型应问用户，不是硬失败 | 不用“全必填才收”；用 missing_fields 提示 |
| R6 | 服务端自动解析文本填字段？ | 会变成硬编码/正则脆弱 | 不做；保持模型填，服务端只校验 |
| R7 | 重复守卫误伤只读工具 | 模板/目录重复调用被终止 | 已允许模板/目录重复；提案重复仍终止以避免循环 |
| R8 | 模型循环消耗 tokens/时间 | 实测一次测试跑 2 分钟以上、多次模型调用 | 保留 MAX_TOOL_CALLS；不放开提案重试 |

---

## 5. v2 修订

1. **保留模板工具 + fields 管线**，不回退已通的管道。
2. **不做空 fields 硬失败**：避免循环与 N:N 退化；改为返回 `missing_fields` 供 UI/模型参考。
3. **覆盖度评测**：对固定材料集，统计 proposal fields 覆盖模板必填项的比例；低于阈值再迭代提示词/模型，不靠猜。
4. **工具选择**：可研究“先模板后提案”的状态约束，但要作为能力策略评估，不做按文件类型写死。
5. **auto 字段系统注入**：执行端补项目名/编号/日期，模型不需要问。
6. **失败可诊断**：proposal 里记录 `missing_fields`、`template_form`，前端展示“待补字段”。

---

## 6. 当前实现状态

已完成：

- `record_field_template` 工具与 ToolSpec；
- 提案 schema `fields`；
- runtime 写 event.fields；
- 执行端写 `content_json.fields` + 同名列；
- 提示词规则（模板、auto、材料优先、验收示例）；
- 修复提示词花括号 500；
- 附件 id 错误提示。

未达成：

- 模型自主填满字段：实测仍 `fields={}` / 追问 auto 字段；强制守卫会循环，已回退。
- 覆盖度评测与 missing_fields 展示未实现。

结论：**管线完成，效果 INCONCLUSIVE**；下一轮先做评测集与覆盖度指标，再决定提示词/工具策略，避免继续用硬拦截把 N:N 弄坏。

---

## 7. 2026-12-04 修复更新（验收类型已验证）

三个根因已定位：

1. `_available_schemas` 优先用 `agent_tools.openai_tool_schema(spec)`，提案 `ToolSpec.input_schema` 没有 `fields`；runtime 的 `_EXTRA_SCHEMAS` 未被使用 → 模型看不到字段入口。
2. `validate_plan` 要求 `event.fields = {表单代码: {字段: 值}}`；runtime 传扁平 `{字段: 值}` → “事项专用字段格式无效”，模型反复重试。
3. `_create_imported_record` 的验收分支用 `record.acceptance_result = treatment or None` 覆盖了 `supervision_conclusion` 映射 → 验收结论为空。

修复：

- 把 `fields` 加进真正发给模型的 `ToolSpec.input_schema`。
- runtime 按 `record_field_spec.form_for_record_type()` 包成 `{form: fields}`。
- 执行端解包嵌套/扁平 fields，并做 `supervision_conclusion → acceptance_result` 语义映射。
- 验收结论优先从 fields 取值，不被空 treatment 覆盖。

验证（field-test-11，plan 148）：

- 模型调用 `record_field_template`；
- proposal fields 含 `acceptance_type/section/acceptance_content/self_check_conclusion/supervision_conclusion/photo/acceptance_participants`；
- `validate_plan` 通过；
- record 503：`acceptance_result=合格`、`acceptance_participants=中铁十二局 张三、李四`、`content_json.fields` 全量；
- 提交 503 只剩“先生成文书并完成必签项”，字段已完整。

结论修正：**验收类型的字段填写已修复并验证**；仍需对巡视/旁站/见证等类型做同样覆盖度测试，不能直接外推。

### 7.1 旁站验证（record 507）

- 模型填 9 个字段；执行成功。
- `station_process=混凝土浇筑`、`station_start_time=20:00`、`station_end_time=22:30`、`worker_count=8`。
- 修复：
  - `worker_count` 字符串提取数字，避免写 Integer 列 500；
  - 旁站分支优先用 fields 的 start/end，不再被空 event 值覆盖；
  - 中文时间 `YYYY年M月D日H时M分` 归一化。

验收 + 旁站已验证；巡视/见证待测。

### 7.2 四类验证补齐（2026-12-04）

| 类型 | record | 结果 |
|---|---|---|
| 验收 | 503 | 7 字段落库，验收结论合格 |
| 旁站 | 507 | 工序/起止时间/人数落库 |
| 巡视 | 510 | 巡视开始时间 09:00 落库 |
| 见证 | 511 | 材料/规格/数量/单位/结论落库 |

额外修复：巡视时间被 `skip_columns` 跳过；`start_time` 别名按类型分配（旁站→station，巡视→inspection）。

结论：**四类核心记录的模板填写与落库均已验证**；剩下文书生成/签认与真机 UI。

### 7.3 文书生成门槛（record 512）

- fields 只在 `content_json.fields` 时，表式校验读不到，报缺 3 项。
- 将 fields 平铺到 `content_json` 顶层后，只剩“举牌验收照片”。
- `photo` 文本“已拍摄存档”不等于真实图片；表式需要图片路径/附件。
- 结论：字段链路已打通到表式门禁；真实照片场景仍需验证，纯文本验收记录不能生成文书。

### 7.4 验收端到端闭环（record 514）

- 真实照片附件（attachment 30）→ runtime 读图/模板/字段/evidence
- execute → record 514，`inspection_photos` 写入附件路径
- 生成 doc 476（`YS-00514`，acceptance_record）
- chief 线下签认 `acceptor` → 200
- 提交 514 → 200；审批 → 200；归档 → 200
- inspector 尝试签认 → 403“当前项目岗位无权签认该类记录”（权限边界正确）

修复：执行端把 `AgentAttachment` 图片按证据写入 `inspection_photos/witness_photos`，否则表式照片永远缺。

结论：**验收（带照片）端到端闭环已验证**；旁站/巡视/见证的签认-提交链路仍需分别验证。

### 7.5 表式路由修正（市政项目）

- 模板工具原先用静态 `form_for_record_type`，市政项目仍给房建 GD-B-212；改为 `form_routing.default_record_form(record_type, project)`。
- record 518（市政旁站）模板变为 `shijian_9_pangzhan`，fields 含 `supervision`，文书 doc 477 生成成功。
- 但市政监-9 模板没有 `station_process` 字段，签认/提交仍报“旁站关键工序”——模板与校验口径不一致，未闭环。
- 不能把施工内容伪装成关键工序；需补模板字段或按表式区分校验。

### 7.6 四类记录闭环完成

- 旁站：市政监-9 校验改为表式感知，record 518/doc 477 闭环。
- 巡视：`resolve_record_form` 补 `inspector` 读取，record 519/doc 478 闭环。
- 见证：修正 `sampler` 错映射（原读 acceptance_participants），record 520/doc 479 闭环。
- 验收：record 514/doc 476 闭环。

| 类型 | record | doc | 提交/审批/归档 |
|---|---|---|---|
| 验收 | 514 | 476 | ✅ |
| 旁站 | 518 | 477 | ✅ |
| 巡视 | 519 | 478 | ✅ |
| 见证 | 520 | 479 | ✅ |

结论：**四类核心记录端到端闭环全部验证**。

### 7.7 自动化套件与波动

- `scripts/records_e2e_suite.py` 首轮 3/4：验收在签认阶段缺 `acceptance_participants`（模型漏填，record 521）。
- 定向重跑 record 525/doc 484 闭环（submit/approve/archive 200）。
- 提示词新增：验收即使有照片也必须填 `acceptance_participants`；巡视 `inspector`；见证 `sampler`。
- 结论：链路可闭环，但模型输出有波动；需要保留失败重跑与覆盖度观测。

### 7.8 第二轮回归 4/4

规则 19 部署后重跑四类套件：

| 类型 | record | doc |
|---|---|---|
| 验收 | 526 | 485 |
| 旁站 | 527 | 486 |
| 巡视 | 528 | 487 |
| 见证 | 529 | 488 |

全部 submit/approve/archive 200。首轮验收漏 participants 的问题未复现；仍需持续回归观测，不能把单次 PASS 当稳定。









