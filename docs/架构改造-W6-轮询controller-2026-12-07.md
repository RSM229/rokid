# W6：进度轮询 controller 抽离（2026-12-07）

## 1. 目标

把 Agent 页的进度轮询从 `index.ts` 抽到 `progress-poller.ts`：

- 轮询定时器/退避；
- active request / sequence / in-flight；
- 404/403 停止策略；
- terminal 收尾；
- 不直接依赖页面 setData。

## 2. 改动

新模块 `pages/agent/progress-poller.ts`：

```ts
createProgressPoller(host): {
  start(requestId): void
  stop(): void
  poll(requestId): Promise<void>
  isActive(requestId): boolean
}
```

host：

```ts
fetchTrace(requestId, afterSequence)
onEvents(requestId, events)
onTerminal(requestId, statusCode?)
startedAt(requestId)
isLoading()
```

页面保留：

- `ensureProgressPoller()` 注入 host；
- `pollAgentProgress/startAgentProgressPolling/stopAgentProgressTimers` 委托；
- 事件 upsert / message terminal 的 setData 仍在页面。

## 3. 规模

```
index.ts 7408 -> 7347（-61）
progress-poller.ts 112
```

## 4. 测试更新

`agent-kb-mention.test.cjs`：

- 源码扫描加入 `progress-poller.ts`；
- 404 断言常量改为 `AGENT_PROGRESS_404_GRACE_MS`。

## 5. 验证

```
npx --no-install tsc -p tsconfig.json --noEmit
通过

npm test
# tests 224
# pass 224
# fail 0
```

## 6. 边界

- 未跑真机/开发者工具 e2e；
- 轮询定时器行为只靠 tsc/现有源码断言，没有真实网络联调；
- 404 宽限期/退避策略逐行搬运，未改语义；
- 页面仍持有 activeProgressIndex 等 data 字段。
