# W6：进度批量写入 controller 抽离（2026-12-07）

## 1. 目标

把 Agent 页的进度事件批量写入队列从 `index.ts` 抽到
`progress-writer.ts`：

- pending 队列；
- 60ms 批处理定时器；
- 串行写入队列；
- terminal 立即 flush；
- 失败不影响业务。

页面只保留事件构造、本地 upsert 和 host 回调。

## 2. 改动

新模块 `pages/agent/progress-writer.ts`：

```ts
createProgressWriter(host): {
  report(requestId, payload): Promise<void>
  flush(): Promise<void>
}
```

host：

```ts
sendBatch(requestId, events) => Promise<raw events>
onPersisted(requestId, raw) => void
```

`index.ts`：

- 删除 `progressWriteQueue/pendingProgressWrites/progressBatchTimer`
  和 `PendingProgressWrite`；
- 新增 `ensureProgressWriter()`；
- `flushAgentProgressWrites` 委托 writer.flush；
- `reportAgentProgress` 构造事件 + 本地 upsert 后调用 writer.report。

## 3. 规模

```
index.ts 7451 -> 7408（-43）
```

## 4. 验证

```
npx --no-install tsc -p tsconfig.json --noEmit
通过

npm test
# tests 224
# pass 224
# fail 0
```

## 5. 边界

- 未跑真机/开发者工具 e2e；
- 网络批量写入只靠 tsc/现有测试，没有真实后端联调；
- terminal 仍立即 flush，非 terminal 仍 60ms 批处理；
- 失败仍静默，不阻塞业务。
