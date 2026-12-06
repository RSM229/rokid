# 架构改造 Slice 23：hazard proposal 拆出（2026-12-06）

## 1. 搬迁内容

从 `agent_tools.py` 搬到 `app/services/agent_tools_proposals.py`：

- `_proposal_create_hazard`

该函数自包含，仅依赖：

- `AgentProposal`
- `AgentAttachment/select`
- `agent_tool_base._ok`

agent_tools 保留 handler alias，registry 引用不变。

## 2. 规模

```
agent_tools.py 5135 → 5092 行
agent_tools_proposals.py 新增 50 行
```

累计：

```
5912 → 5092 行，约 -820 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_hazard_candidates.py
tests/test_agent_runtime_schema_trim.py
tests/test_tool_output.py
14 passed
health 200
```

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 5. 风险

- `_proposal_create_work_records`（约 127 行）仍留在大文件；
- 其依赖可能更多，下一刀先做源码级确认；
- proposal 模块尚只有 hazard 一个工具，职责暂时偏窄，后续会补 work_records。

## 6. 下一步

1. 分析 `_proposal_create_work_records` 依赖；
2. 若只依赖表单/字段 helper，搬 proposals；
3. 最后再碰 `_create_work_record` 巨型函数。
