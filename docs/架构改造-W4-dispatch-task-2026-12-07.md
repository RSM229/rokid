# W4 第二刀：dispatch_task 拆出（2026-12-07）

## 1. 目标

把 `_dispatch_task` 从 agent_tools 拆到 `agent_tools_tasks.py`，
保留 registry alias；不改变派单行为。

## 2. 改动

新模块 `app/services/agent_tools_tasks.py`：

- `_dispatch_task`
- 依赖：`task_service.create_task`、permissions、Task models、audit、base。

agent_tools 保留 alias，registry 引用不变。

## 3. 已知事务缺口（未在本刀修复）

`_dispatch_task` 当前：

1. 调 `task_service.create_task`，它内部有自己的 UoW 并 commit；
2. 返回后 `audit(...)` 再 `ctx.db.commit()`。

因此派单与审计是 **两段事务**，不是原子的。

本刀只做 move-only，在代码注释里标记：

```text
已知缺口：create_task 已在自己的 UoW 提交；audit 这里是第二段事务。
后续应把 audit 回调传给 create_task，合并成一个 UoW。
```

下一步若要修，需要让 `create_task` 接受 after_commit/审计回调，或让应用层
统一 UoW，不能直接删第二次 commit（否则 audit 会丢）。

## 4. 规模

```
agent_tools.py 4052 → 3973（-79）
funcs 101 → 100
```

## 5. 验证

```
test_agent_tasks.py（新增）
  stub create_task；断言 audit + commit=1 + task_id
  1 passed

test_szjt_task_integration.py
test_szjt_todo_hook.py
test_agent_runtime_schema_trim.py
27 passed
```

### 测试 patch 修正

`test_szjt_task_integration` 原先 patch：

```python
app.services.permissions.member_role_codes
```

但 `task_service`/router 分别以不同方式引用该函数，导致假失败。
已按实际引用补 patch：

- `app.services.task_service.member_role_codes`
- `app.services.permissions.member_role_codes`（router 局部 import）

这是测试修正，不改业务代码。

## 6. 边界

- 派单/审计两段事务仍是已知缺口；
- task_service 的 UoW 已在 W2 完成；
- registry 仍在 agent_tools；
- 其他写工具未拆。

## 7. 下一刀

W4 继续：

1. 修 dispatch_task 的两段事务（audit 进 task UoW）；
2. 或拆其他外围写工具；
3. 最后碰 `_create_work_record` 类型逻辑。
