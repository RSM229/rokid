# 后端优化 Round 20：DB pool 15→20（2026-12-06）

## 1. 问题

单进程直调 runtime 16 并发时：

```
QueuePool limit of size 5 overflow 10 reached
timeout 30s
```

SQLAlchemy 默认 pool_size=5、max_overflow=10，即每个 worker 最多 15 个 DB 连接。Agent 请求的 session 会贯穿模型调用，单进程 16 并发就排队超时。

## 2. 改动

MySQL 分支：

```python
engine_options["pool_size"] = 10
engine_options["max_overflow"] = 10
```

即每 worker 20 连接：

```
6 worker × 20 = 120 < MySQL max_connections 151
```

仍留 31 个连接给健康检查/监控/迁移。

## 3. 验证

直调 runtime 16 并发：

```
N 16 errors []
p50 7,321ms
p95 11,842ms
max 13,654ms
```

- 不再 QueuePool timeout；
- 死锁日志已为 0；
- p50 仍高，模型尾部未解决，不能宣称延迟优化。

回归：

```
tests.test_model_profiles
tests.test_agent_runtime_schema_trim
tests.test_agent_conversation_history
Ran 16 tests
OK
health 200
```

## 4. 风险

- 120 连接接近 151，若再扩 worker/副本需重新算；
- 每个请求长期占连接，pool 提高只是扩容，不是缩短持有时间；
- Agent 仍然每请求一个 DB session 贯穿模型等待。

## 5. 下一步

1. 评估把 DB session 从模型等待中释放（更根本）；
2. 监控 `gdjl_db_pool_checked_out`；
3. 不继续盲目扩 pool；
4. p95 继续分段。
