# 后端优化 Round 32：runtime 隔离实验（仍 INCONCLUSIVE）

## 1. 实验

同进程 8 并发直调 `agent_runtime_v2.run`，逐步关闭：

1. session/progress 事件写入；
2. limiter.slot（模型信号量）。

## 2. 结果

| 场景 | p50 | p95 |
|---|---:|---:|
| runtime 原版 8 并发 | 4,956ms | 6,938ms |
| 关闭事件写入 | 4,923ms | 6,890ms |
| 再关闭 limiter.slot | 4,836ms | 6,809ms |
| 模型直连 8 并发 | **1,744ms** | 2,135ms |

结论：

- 事件写入不是主因；
- Redis limiter 不是主因；
- runtime 内 model 调用仍比直连慢约 3s；
- payload 在 Round17 已证明完全相同；
- 剩余差异在 **runtime 的 HTTP 客户端/进程上下文**，不是 DB/事件/限流。

## 3. 可能方向

- 服务进程内共享 httpx client 的 stale keepalive 连接；
- uvicorn 事件循环下的连接池行为；
- provider 对长连接/连接复用的队列策略；
- 需要用 `Connection: close` 或定期回收连接做 A/B。

## 4. 判定

- 本轮无代码改动；
- 明确排除 DB 写入和 limiter；
- p95 仍未解决，标 **INCONCLUSIVE**；
- 不做无证据的连接重写。

## 5. 下一步

1. A/B `Connection: close`；
2. 定期回收共享 httpx client；
3. 检查 provider 长连接行为；
4. 真实任务 p95。
