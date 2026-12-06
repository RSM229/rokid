# 前端性能 P5a：progress 轮询退避（2026-12-06）

## 1. 改动

原来固定 1.2s 轮询，长等待时不停发空请求。

现在：

- 连续 3 次空轮询 → 2.4s；
- 6 次 → 3.6s；
- 9 次 → 4.8s；
- 封顶 5s；
- 一旦有新事件 → 回到 1.2s；
- terminal → 停止轮询；
- 切换/停止时重置 idle 计数和间隔。

实现位于 `pollAgentProgress`：

```ts
progressIdlePolls += events.length ? -progressIdlePolls : 1
factor = min(4, floor(progressIdlePolls / 3) + 1)
delay = min(5000, 1200 * factor)
```

## 2. 理论收益

固定 1.2s 在 60s 空闲期约 50 次请求；退避后约 12–15 次，理论下降约 **70%**。

但这只是按间隔推算，不是实测：

- 实际一个 Agent 轮次可能 7–9s，空轮询次数有限；
- 没有真实网络/电量/后端 QPS 数据；
- 退避会让空闲进度更新变慢。

## 3. 风险

- 如果服务端事件延迟落库，退避可能让用户晚 2–5s 看到进度；
- `terminal` 事件仍会停止；但若 terminal 丢失，轮询会以 5s 间隔继续，直到 404/403 或页面卸载；
- clock 计时器仍每秒 setData（单条路径），未退避；
- 没有取消进行中的请求，只有停止后续定时器。

## 4. 验证

```
typecheck -> 通过
tests -> 224/224
```

没有真机实测；请求数下降是理论值，标 **INCONCLUSIVE**。

## 5. 下一步 P5b

- 评估 SSE/WebSocket 替代轮询；
- 或 runtime stream 与 progress 合并；
- 用真机 network 面板统计实际请求数。

## 6. 提交

见本轮 commit。
