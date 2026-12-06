# W3 S5：平行检验独立 use case（2026-12-07）

## 1. 目标

把 `_create_work_record` 里的平行检验分支（约 84 行）抽成独立 use case，
拥有自己的 UoW，不再混在 800 行工具函数中。

## 2. 改动

### audit_log

`_audit` 从 agent_tools 下沉到 `app/services/audit_log.py`：

- 只 add/flush，不 commit；
- agent_tools 用 `audit as _audit` 兼容旧调用；
- 平行检验模块复用同一审计函数，不反向 import agent_tools。

### work_record_parallel

新增 `app/services/work_record_parallel.py`：

- `create_parallel_inspection(ctx, args, record_date, section, location, content, draft_version)`
- 负责：表单合同解析、缺失/冲突/确认、权限、构造 `ParallelInspection`、写入 + 审计 + commit；
- 独立 UoW，commit 恰好 1 次。

`_create_work_record` 只保留路由：

```python
if record_type == "平行检验":
    return await create_parallel_inspection(...)
```

## 3. 规模

```
agent_tools.py 4367 → 4288（-79）
audit_log.py 新增
work_record_parallel.py 新增
```

## 4. 验证

```
test_work_record_parallel.py（新增）
  FakeDb + stub 表单合同
  断言：独立 UoW、commit=1、rollback=0、返回平行检验卡片
  1 passed

test_work_record_builder.py
test_agent_acceptance_contract.py
test_agent_write_through.py
45 passed, 2 failed（2 个既有 write_through 基线）
```

生产：

```
health=200
```

## 5. 风险

- `draft_version` 由主函数计算后传入，没有把 `_draft_context_version` 搬走；
- 平行检验的字段合同行为逐行搬运，未改 SQL；
- 审计函数下沉后所有旧 `_audit` 调用走 alias；
- 主函数仍保留其他类型专属逻辑。

## 6. 下一刀

W3 S7：表单合同解析抽离，或先做 W9-B `QualityHazard` 数据库迁移。

按当前风险，优先 S7：把 `resolve_event_form` 的调用与合同快照组装抽成协作者，
再进入 repository/application 分层。
