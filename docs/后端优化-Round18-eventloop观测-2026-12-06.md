# 后端优化 Round 18：event loop lag 观测（仍 INCONCLUSIVE）

## 1. 改动

新增指标：

```
gdjl_event_loop_lag_seconds
```

`main.py` lifespan 启动 monitor，每 100ms 测一次调度延迟：

```python
started = time.monotonic()
await asyncio.sleep(0.1)
lag = max(0, (time.monotonic() - started) - 0.1)
```

## 2. 实测

16 并发 Agent：

```
p50 7,272ms
p95 11,830ms
max 13,678ms
```

event loop lag：

```
max current: 0.00028s
max_over_time 2m:
  backend-2: 0.364s
  backend-3: 0.270s
  backend-1: 0.00028s
```

结论：

- event loop 有短暂 0.36s 抖动；
- 但远不足以解释 7–13s；
- **不是 event loop 饱和/阻塞**。

## 3. 已排除

- payload：Round17 hash 完全相同；
- 进程数：2 进程各 8 并发直连 p50 2.97s；
- 连接池：共享 client 直连 16 并发 3.0s；
- prompt/tools/max_tokens/thinking：payload 一致；
- DB pre/post：phase 1–50ms / 0–6ms；
- limiter 排队：queue_wait 0.7–4.3ms；
- event loop：最大 0.36s。

## 4. 未解释

Agent runtime 的 model 等待比直连慢 2–4 倍，但：

- 同一 payload；
- 同一 model gateway 函数；
- 同一进程池；
- 同一连接池；
- 同一 event loop 指标正常。

可能剩余方向：

- provider 对请求来源/连接的行为；
- HTTP/1.1 连接复用与并发连接数；
- runtime 事务/连接占用导致的 TCP/回调延迟；
- 本地 provider 自身的队列策略。

## 5. 回归

```
test_model_gateway*: 8 tests OK
health 200
```

lag 指标保留，供后续监控。

## 6. 下一步

1. 统计 Agent vs 直连的出站 TCP 连接数；
2. A/B 调整 httpx `max_connections`/keepalive；
3. 用同一进程直接调用 runtime run，排除 HTTP/worker；
4. 仍不做无证据的并发扩容。
