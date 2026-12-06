# 架构改造 Slice 24：work records proposal 拆出（2026-12-06）

## 1. 搬迁内容

从 `agent_tools.py` 搬到 `app/services/agent_tools_proposals.py`：

- `_proposal_create_work_records`

依赖：

- `AgentReviewPlan`
- `agent_review_plan`
- `agent_tools_read._norm_record_type`
- `agent_tool_base._ok/_invalid`
- `json/datetime/select`

agent_tools 保留 handler alias，registry 引用不变。

## 2. 规模

```
agent_tools.py 5092 → 4968 行
agent_tools_proposals.py 50 → 184 行
```

累计：

```
5912 → 4968 行，约 -944 行
```

## 3. 验证

```
import smoke: ROUTES 47
tests/test_agent_runtime_schema_trim.py
tests/test_agent_write_through.py
28 passed, 2 failed
```

2 个失败：

- `test_video_phrases_are_write_through`
- `test_write_through_creates_record_even_with_missing_required_fields`

`git stash` 还原 agent_tools/proposals 后，同样 2 个失败；属于既有
`_create_work_record` 必填字段行为问题，不是本轮搬迁引入。

## 4. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 5. 风险

- proposals 模块现在含 hazard + work_records 两个提案，职责成形；
- `_create_work_record` 仍在 agent_tools，2 个基线测试失败未修；
- 提案 payload 行为逐行搬运。

## 6. 下一步

1. 处理 `_create_work_record` 巨型函数；
2. 或先抽 conversation/trace；
3. 不把基线失败算到重构头上。
