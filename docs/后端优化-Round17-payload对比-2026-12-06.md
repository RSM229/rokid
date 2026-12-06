# 后端优化 Round 17：payload 逐字段对比（仍 INCONCLUSIVE）

## 1. Agent payload

抓到的 Agent 实际 payload：

```
sha=f33014160f54
len=13423
model=deepseek-v4.1-flash
temp=0.2
max=16384
think=False
msgs=[('system', 2428), ('user', 5)]
tools=30
choice=auto
```

## 2. 直连 payload

同一份 system/user/tools 直连：

```
sha=f33014160f54
len=13423
```

**hash 完全相同**。

## 3. 并发对比

同一 payload：

- 直连 16 并发：p50 **2.98s**；
- Agent 16 并发：p50 **5.5–7.2s**；
- 2 个进程各 8 并发直连：p50 **2.97s**；
- 因此不是 payload、不是进程数、不是连接池。

## 4. phase

```
pre_model 1–50ms
model 2700–17700ms
post_model 0–6ms
```

- model 占 99.8%；
- DB pre/post 很小；
- Agent 慢在 model 调用等待，但直连同 payload 不慢。

## 5. 判定

剩余差异只可能在 runtime 的异步/事件循环/DB 调用上下文：

- 可能是事件写入/DB 操作阻塞 event loop，拖慢所有 model 回调；
- 也可能是 runtime 的 limiter/Redis 路径；
- 但 queue_wait 只有 0.7–4.3ms，不像 limiter 排队；
- 本轮 **INCONCLUSIVE**，不宣称修复。

## 6. 回归

```
test_model_gateway*: 8 tests OK
health 200
```

临时 payload 日志已移除，三副本干净重启。

## 7. 下一步

1. 测 event loop lag；
2. A/B 关闭会话事件写入，看 Agent16 是否恢复；
3. 查 SQLAlchemy/Redis 同步回调；
4. 不改 prompt/并发，先定位 runtime 阻塞源。
