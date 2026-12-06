# 架构改造 Slice 1：hazard rectification 服务下沉（2026-12-06）

## 1. 目标

第一刀只做 move-only，不改变行为：

- 把 `routers/hazard.py::create_rectification_doc` 的业务体抽到
  `app/services/hazard_rectification.py`；
- router 保留同名 wrapper（旧测试/旧 import/patch 不变）；
- `agent_tools` 直接调用 service，不再 import `routers.hazard` 的该函数。

## 2. 源码级影响

- `create_rectification_doc` 原函数 139 行 → router wrapper 18 行；
- 新增 service 接收显式 `hazard_id/project_id/user/deadline`；
- router wrapper 仍用 `require_project_id(user)`，保留 `_write_project_id` 语义；
- Agent tool 传 `ctx.project_id`；
- service 不再 import routers，方向变为 router → service。

## 3. 验证

```
tests/test_hazard_rectification_agent.py: 1 passed
tests/test_record_fields_repair.py: 40 passed, 2 failed
```

2 个失败：

- `test_day_aggregate_contains_all_daily_sources`
- `test_repeat_generation_keeps_signed_snapshot`

失败堆栈在 `app/routers/signature.py` 的 Word 模板签认栏定位，不在本次改动的
hazard/agent_tools 路径；先按**基线/环境问题**记录，不归因于本刀，也不在本刀修复。

核心回归：

```
tests.test_model_profiles
tests.test_agent_runtime_schema_trim
tests.test_agent_conversation_history
Ran 21 tests OK
```

## 4. 依赖指标

新增 `cloud-backend/scripts/arch_metrics.py`，当前：

```
modules=232 edges=1043 cycles=8
service_to_router=8
agent_endpoints=42
agent_tools lines=5913 funcs=164
routers/agent lines=5507 funcs=104
runtime_v2 lines=1599 funcs=29
```

说明：

- 第一刀只移走 rectification 一个函数；
- `agent_tools` 仍从 `routers.hazard` import `create_reply_doc/recheck_hazard`；
- 因此 **service→router 边仍是 8**，本刀不宣称已破环；
- 下一刀：把 reply/recheck 也下沉，才能消掉 hazard 边。

## 5. 判定

- keep：代码更短、方向更正确、旧测试通过；
- 未完成：hazard 边仍在；
- 不部署结论：文件已同步到 host，但生产进程尚未重启；行为等价，等后续切片一起重启/验收。

## 6. 下一步

1. 下沉 `create_reply_doc` / `recheck_hazard`；
2. 复查 service→router 7/8；
3. 处理 `routers.task` / `routers.form_doc` 两条 Agent 工具边；
4. 再做 tools 拆分。
