# W6 第二刀：progress metrics 纯函数下沉（2026-12-07）

## 1. 目标

把页面里的 `formatTokenCount/progressMetricsText` 纯格式化逻辑移到
`services/agent-progress.ts`，页面只做渲染。

## 2. 改动

`services/agent-progress.ts` 新增：

- `ProgressMetricsInput` 窄接口；
- `formatTokenCount`（内部）；
- `progressMetricsText(message)`。

`pages/agent/index.ts`：

- 删除本地两函数；
- 从 `services/agent-progress` import `progressMetricsText`；
- 所有调用点不变。

### 类型调整

`AgentRunMeta.context_ratio` 可为 `null`，接口同步改为：

```ts
context_ratio?: number | null
```

对象字面量会带 `progressTerminal` 等额外字段，接口显式允许：

```ts
progressTerminal?: unknown
```

不用 `[key: string]`，避免要求页面 `Message` 也有索引签名。

## 3. 规模

```
index.ts 7635 → 7602（-33）
agent-progress.ts +约 50
```

## 4. 验证

```
npx --no-install tsc -p tsconfig.json --noEmit
通过
```

没有跑微信 e2e。

## 5. 风险

- 纯格式化行为逐行搬运；
- 接口放宽是为兼容页面 Message，未改运行时；
- 小程序需重新编译/上传。

## 6. 下一刀

W6 继续：

1. 拆 progress 轮询/批量写入 controller；
2. 拆 inline review/forms；
3. 最后拆录音/发送。
