# W3 application：work_record 写用例下沉（2026-12-07）

## 1. 目标

把 `_create_work_record` 末尾的 `add/flush/audit/commit` 收进应用用例，
工具函数只负责构造 Draft 并调用。

## 2. 改动

新模块 `app/services/work_record_application.py`：

```python
async def save_work_record(db, user, draft) -> WorkRecord:
    record = build_work_record(draft)
    async with UnitOfWork(db) as uow:
        db.add(record)
        await uow.flush()
        await audit(db, user, "agent_write", {...})
        await uow.commit()
    return record
```

`_create_work_record`：

```python
draft = WorkRecordDraft(...)
record = await save_work_record(ctx.db, ctx.user, draft)
```

- agent_tools 不再 import `UnitOfWork`（平行检验/工作记录都在各自用例内）；
- 审计仍走 `audit_log.audit`；
- 返回 record 供卡片/回复使用。

## 3. 规模

```
agent_tools.py 4228 → 4222（-6）
work_record_application.py 新增
```

行数变化小，是因为 Draft 组装仍在工具函数；本刀价值在事务边界集中。

## 4. 验证

新增 `test_work_record_application.py`：

- FakeDb；
- 断言 `save_work_record` commit=1、rollback=0；
- 行集合包含 WorkRecord + SecurityAudit。

回归：

```
test_work_record_application.py
test_work_record_builder.py
test_work_record_parallel.py
test_work_record_contract.py
test_agent_acceptance_contract.py
test_agent_write_through.py

49 passed, 2 failed
```

2 个失败均为既有 write_through 基线。

生产：

```
health=200
```

## 5. 局限

- `WorkRecordDraft` 组装仍在工具函数（31 字段）；
- `content_json` 的上下文组装仍在工具函数；
- 主函数仍保留类型专属准备、最终确认；
- 还没有独立 repository 查询层。

## 6. 下一刀

W3 剩余主要是“主函数类型专属准备”和 repository 查询层；但 W9-B 数据库迁移更独立。

建议下一刀切到 W9-B `QualityHazard`：

1. 只读盘点该域实际数据/使用面；
2. 加 nullable `officer_user_id` / `responsible_user_id` / `responsible_enterprise_id`；
3. 回填/双写/双读；
4. 不改 API 字段；
5. 先不动 CSV/照片关联，等人员/企业 ID 稳定后再做。

W3 后续可在 W9-B 之后继续。
