# 源码级对齐：多会话恢复与上下文前缀缓存（开发 Loop）

> 设计已冻结：`docs/源码级对齐-多会话与上下文缓存-设计Loop.md` §4D。
> 开发轮规则：每轮先写对齐表（源码锚点 / 设计位置 / 切片 / 不做 / 验收 / 回退），
> 再改代码；结束写证据、偏差、提交。失败立即回退。

## I0：预检、开关、迁移骨架（2026-12-08）

### 对齐表

| 项 | 内容 |
|---|---|
| 源码锚点 | Codex `thread_manager.rs:1440` start_thread；Codex `thread_processor.rs:4809` resume_running_thread；DSH `session/index.ts:977` enter；DSH `agent-loop/index.ts:763` resume；我们 `agent_runtime.py:355 start_request` / `:432 finish_request` |
| 设计位置 | §4D.2 状态机、§4D.4 迁移、§4D.9 开关/灰度、§4D.8 开发切片 |
| 本轮切片 | 1) 设计文档冻结复核；2) 新增 4 个灰度开关 + stale/lock 配置；3) 迁移 SQL 骨架（未执行）；4) 开发 Loop 日志模板 |
| 不做 | 不改 runtime 行为；不执行迁移；不新增表；不改前端；不接 active-run |
| 验收 | core/front 基线记录；config 可导入；迁移文件语法可读；业务行为不变 |
| 回退 | 删除本提交即可；没有 DB 执行 |

### 基线

```
core suite
files=33 ok=33 skipped_files=0 failed_files=0
cases passed=381 failed=0 errors=0

frontend
tsc=ok
# tests 236
# pass 236
# fail 0
```

### 本轮改动

1. `cloud-backend/app/config.py`
   - `AGENT_RUN_RECOVERY` -> `agent_run_recovery_enabled`
   - `AGENT_PROMPT_ENVELOPE_V2` -> `agent_prompt_envelope_v2_enabled`
   - `AGENT_RICH_HISTORY` -> `agent_rich_history_enabled`
   - `AGENT_USER_CHECKPOINT` -> `agent_user_checkpoint_enabled`
   - `AGENT_RUN_STALE_SECONDS`（默认 900）
   - `AGENT_RUN_LOCK_TIMEOUT_S`（默认 3）
   - 全部默认关闭；本轮不读取。
2. `cloud-backend/migrations/2026-12-08_agent_run_state.sql`
   - `cancel_requested`
   - `(user_id, project_id, conversation_id, status, updated_at)` 索引
3. 本文件（I0 对齐表/基线）。

### 验证

- `python -m py_compile app/config.py` 通过；
- 未执行迁移，未改业务路径；
- 基线见上。

### 偏差

无。

### 下一轮 I1

- claim/lock/状态机；
- 源码锚点：Codex `thread_manager.rs:1440`、DSH `session/index.ts:977`、我们 `agent_runtime.py:355`；
- 设计：§4D.2/§4D.3/§4D.4；
- 验收：T1-T4。
