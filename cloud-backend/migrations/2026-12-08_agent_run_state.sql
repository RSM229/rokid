-- 2026-12-08 agent run state (expand-contract)
-- 设计：docs/源码级对齐-多会话与上下文缓存-设计Loop.md §4D.4
-- 只做 additive：新增取消标志 + 按会话/状态查询索引；不删列、不改旧类型。
-- 执行顺序：先本迁移，再部署读写代码；回滚只回代码，不回滚列/索引。

ALTER TABLE agent_request_traces
  ADD COLUMN cancel_requested TINYINT(1) NOT NULL DEFAULT 0;

CREATE INDEX ix_agent_request_traces_conversation_status
  ON agent_request_traces
  (user_id, project_id, conversation_id, status, updated_at);
