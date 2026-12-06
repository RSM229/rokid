# 架构改造 Slice 2：hazard reply/recheck 下沉（2026-12-06）

## 1. 目标

消掉 `agent_tools → routers.hazard`：

- 下沉 `recheck_hazard`
- 下沉 `create_reply_doc`
- 下沉纯函数 `_chain_stage`

## 2. 改动

### services

- `app/services/hazard_stages.py`：纯函数 `chain_stage`；
- `app/services/hazard_rectification.py` 新增：
  - `recheck_hazard(db, *, hazard_id, project_id, user, passed, remark)`
  - `create_reply_doc(db, *, hazard_id, project_id, user, rectify_desc, rechecker)`

### routers/hazard.py

- `recheck_hazard` / `create_reply_doc` 只保留 wrapper；
- wrapper 仍用 `require_project_id(user)`，保留 `_write_project_id` 语义；
- `_chain_stage` 改为 `from app.services.hazard_stages import chain_stage as _chain_stage`；
- router 文件 1391 → 1152 行（约 -239）。

### agent_tools

- `_create_hazard_reply_doc` / `_recheck_hazard` 直接调 service；
- 去掉 `HazardReplyDocRequest/RecheckRequest` 的 `__import__` hack；
- 不再 import `app.routers.hazard`。

## 3. 验证

```
test_hazard_rectification_agent: 1 passed
test_hazard_service_wrappers: 3 passed
test_model_profiles + schema_trim + conversation_history: 21 passed
app import smoke: ROUTES 47
health 200
```

新增 wrapper 委派测试：

- recheck wrapper 传 hazard_id/project_id/passed/remark；
- reply wrapper 传 hazard_id/project_id/rectify_desc/rechecker。

## 4. 依赖门禁

```
modules=233 edges=1048 cycles=8
service_to_router=7   # 8 → 7
```

已消掉：

```
app.services.agent_tools -> app.routers.hazard
```

剩余 Agent 工具边：

```
agent_tools -> routers.form_doc
agent_tools -> routers.task
```

## 5. 风险

- Agent tool 现在传 `ctx.project_id`，不再是 router 的 `require_project_id(user)`；
  对“全部项目 + _write_project_id”账号可能有差异，需要后续 HTTP 回归确认；
- 2 个 `test_record_fields_repair` 基线/环境失败仍在，与本刀无关；
- 生产已重启三副本，health 200。

## 6. 下一步

1. 下沉 `routers.task.create_task`；
2. 下沉 `routers.form_doc.generate_form_from_record`；
3. 复查 service→router 0；
4. 再开始 tools 文件拆分。
