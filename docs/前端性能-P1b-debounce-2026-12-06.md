# 前端性能 P1b：storage debounce 与切换 flush（2026-12-06）

## 1. 改动

`saveCurrentSession` 不再每次调用立即写 storage：

- 先构建当前会话快照；
- 300ms debounce；
- 写 compact 后的 messages（P1a）；
- `flushCurrentSession(sync)` 清理 timer 并立即写。

同步 flush 点：

- `onHide`；
- `onUnload`；
- `openHistory`；
- `loadHistoryItem`；
- `deleteHistoryItem`；
- `newChat`；
- `tryLocalReset`。

目的：避免切换/新建/删除时旧会话被新会话覆盖，或读到旧缓存。

## 2. 为什么没上异步 storage

尝试过 `wx.setStorage` 异步，但存在写队列竞态：

- debounce 的异步写可能尚未完成；
- 删除/清空用同步 `setStorageSync`；
- 旧异步写完成后可能把已删除/已切换的数据覆盖回来。

在没有写队列/版本号的情况下硬上异步，会引入数据不一致。  
因此 P1b 只做 **debounce + compact + 同步写**；异步 storage 留到 P1c，需要：

- 单一 writer 队列；
- epoch/version；
- 删除/清空等待队列；
- 失败重试。

## 3. 验证

```
npm run typecheck -> 通过
npm test -> 224/224
```

没有真机 storage 写入耗时数据，所以：

- “写次数减少”是逻辑事实；
- “主线程不卡/耗时下降多少”标 **INCONCLUSIVE**；
- 300ms 窗口内如果进程被强杀，最后一条可能未写；onHide/onUnload 会同步 flush，但硬杀仍可能丢。

## 4. 限制

- `flushCurrentSession` 仍是同步 `setStorageSync`；
- 300ms debounce 窗口有极小丢数据风险；
- 旧缓存没有迁移/裁剪；
- 仍存完整 raw messages，不是摘要；
- 没有真机采样。

## 5. 下一步 P1c

1. 单一 storage 写队列 + epoch，安全异步化；
2. 旧缓存版本迁移；
3. 只存会话摘要 + 服务端按需恢复；
4. 真机采样（需要 IDE 服务端口/automator）。

## 6. 提交

见本轮 commit。
