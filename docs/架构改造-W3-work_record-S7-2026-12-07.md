# W3 S7：表单合同解析下沉（2026-12-07）

## 1. 目标

把 `_create_work_record` 里的表单合同解析/校验/快照组装抽成协作者，
让主函数不再直接处理合同错误分支。

## 2. 改动

新模块 `app/services/work_record_contract.py`：

- `ContractResult(values, snapshot, error)`
- `resolve_work_record_contract(...)`

负责：

- `resolve_event_form`；
- write-through 清空缺失/冲突；
- 冲突/无效/物化失败 -> 返回 `_need_more` error；
- 成功 -> 返回 values + contract_snapshot。

`_create_work_record`：

```python
contract = resolve_work_record_contract(...)
if contract.error:
    return contract.error
for key, value in contract.values.items():
    args[key] = value
contract_snapshot = contract.snapshot
```

最终确认 `_require_confirmation` 仍留在主函数（下一刀再处理）。

## 3. 规模

```
agent_tools.py 4288 → 4228（-60）
work_record_contract.py 新增
```

## 4. 验证

新增 `test_work_record_contract.py`：

- 成功：values 过滤空值、snapshot 含 form_code/version；
- 冲突：返回 `need_more` error。

回归：

```
test_work_record_contract.py
test_work_record_builder.py
test_work_record_parallel.py
test_agent_acceptance_contract.py
test_agent_write_through.py
48 passed, 2 failed
```

2 个失败均为既有 write_through 基线。

生产：

```
health=200
```

## 5. 风险

- 合同协作者仍接收 mutable `args` 作为表单输入；
- 成功 values 由主函数回写到 args，保持旧语义；
- 最终确认仍在主函数；
- 合同错误文案逐行搬运，未改文案。

## 6. 下一刀

W3 进入 repository/application 分层，或 W9-B QualityHazard。

优先 repository：把 `add/flush/audit/UoW` 从工具函数抽到 `work_record_repository`，
主函数只保留“构造 Draft + 调用例”，然后再做 W9-B。
