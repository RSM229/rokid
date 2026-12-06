# W3 第二刀：work_record 写路径收进局部 UoW（2026-12-07）

## 1. 范围

`_create_work_record` 内原本有两处直接提交：

- 平行检验分支：`ctx.db.commit()`
- 工作记录主路径：`ctx.db.commit()`

本刀把它们改为局部 `UnitOfWork`，构造/校验逻辑不动、SQL 字段不动、返回字段不动。

## 2. 改动

平行检验：

```python
async with UnitOfWork(ctx.db) as uow:
    ctx.db.add(parallel)
    await uow.flush()
    await _audit(...)
    await uow.commit()
```

工作记录：

```python
async with UnitOfWork(ctx.db) as uow:
    ctx.db.add(record)
    await uow.flush()
    await _audit(...)
    await uow.commit()
```

语义：

- flush 取得 id；
- audit 与业务写入同一事务；
- audit 失败 -> UoW rollback，不落半写；
- commit 失败 -> rollback，不返回成功卡片。

## 3. 证据

AST 检查 `_create_work_record` 内：

```text
direct_db_commits = []
uow commits = 2（平行检验/主路径各 1）
```

agents_tools 行数：

```
4370 → 4373（+3，import/缩进）
```

## 4. 验证

```
test_agent_write_through.py
test_agent_acceptance_contract.py
42 passed, 4 failed
```

4 个失败与上一刀完全相同：

- 2 个 write_through 既有基线；
- 2 个 acceptance 源码字符串断言旧布局。

没有新增失败。

生产：

```
health=200
```

## 5. 局限

- UoW 只覆盖“写库段”，没有覆盖 S5 类型专属准备和 S7 表单合同解析；
- `_create_work_record` 仍约 774 行；
- 平行检验分支仍在同一函数内，后续应独立 use case；
- 事务内仍可能包含表单合同计算（CPU），但不含 AI/网络；
- 只解决 commit 边界，不解决 args 隐式变异。

## 6. 下一刀

优先 S9：把 `WorkRecord` 构造抽成 `build_work_record(...)` 纯函数。

- 输入显式 DTO/字段；
- 输出 ORM 实体；
- 不碰 DB；
- 用当前 args 做等价测试；
- 后再把 repository/application 分层。

S5 平行检验独立 use case 放在 S9 之后，避免同时动两处类型逻辑。
