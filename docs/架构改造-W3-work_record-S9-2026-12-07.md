# W3 S9：WorkRecord 纯构造下沉（2026-12-07）

## 1. 目标

把 `_create_work_record` 里 54 行的 `WorkRecord(...)` 构造抽成纯函数，
不读 `args/ctx`、不做 DB，便于单测和后续 repository/application 分层。

## 2. 改动

新模块 `app/services/work_record_builder.py`：

- `WorkRecordDraft`：显式字段 DTO；
- `build_work_record(draft)`：只构造 ORM 实体，固定 `status=draft`。

`_create_work_record` 改为：

```python
record = build_work_record(WorkRecordDraft(...))
async with UnitOfWork(ctx.db) as uow:
    ...
```

`content_json` 的组装仍在 agent_tools（因为依赖 `_content_raw/_wm_tail/contract_snapshot` 等上下文），
builder 只接收最终 dict。

## 3. 规模

```
work_record_builder.py 新增 90 行
agent_tools.py 4373 → 4367（构造块换成 DTO，约 -6）
```

本刀价值不在行数，而在：

- 构造可纯测；
- 字段映射显式；
- 后续 repository 可复用。

## 4. 验证

```
tests/test_work_record_builder.py
tests/test_agent_acceptance_contract.py
tests/test_agent_write_through.py

45 passed, 2 failed
```

2 个失败均为既有 write_through 基线，没有新增失败。

生产：

```
health=200
```

## 5. 局限

- `content_json` 的上下文组装仍在工具函数；
- DTO 字段较多（31 个），后续可分组为 `StationFields/WitnessFields`；
- 构造纯化后，`_create_work_record` 仍负责类型专属逻辑和表单合同；
- UoW 仍只覆盖写库段。

## 6. 下一刀

W3 S5：平行检验分支独立 use case。

- 从 `_create_work_record` 抽出平行检验准备/校验/写入；
- 单独 UoW；
- 主函数只路由到该 use case；
- 用 `parallel` 相关测试/API golden 验证。

之后再做 S7 表单合同解析抽离，最后才考虑整函数瘦身。
