# 后端优化 Round 33：Connection: close A/B（无效，已回退）

## 1. 假设

runtime 内 model 调用比直连慢，可能是共享 httpx 的 stale keepalive 连接。

## 2. 实验

只对 Agent 用的 `chat_completion_message` 加：

```
Connection: close
```

8 并发全任务：

```
N 8 ok 8
p50 4,918.8ms
p95 6,904.8ms
max 6,907.9ms
```

对照（keepalive）：

```
runtime 8 并发 p50 4,955.7ms / 4,923ms
```

## 3. 结论

- `Connection: close` 没有改善；
- stale keepalive 不是主因；
- 已回退 header；
- 保留正常连接复用。

## 4. 回归

```
test_model_gateway*: 8 tests OK
health 200
```

三副本已重启。

## 5. 判定

- 排除 stale keepalive；
- runtime 内 model 慢 3s 仍未解释；
- p95 **INCONCLUSIVE**；
- 不做无证据的连接重写。

## 6. 下一步

1. 对比 runtime 与直连的 TCP 连接数；
2. 检查 provider 长连接队列；
3. 真实任务 p95；
4. 不再重复 Connection close。
