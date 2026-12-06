# W7 第四刀：SSE error golden（2026-12-07）

## 1. 目标

在已固定的 `meta/reasoning/answer/done` 之外，补异常路径的事件契约。

## 2. 实现

`tests/test_api_sse_golden.py` 新增 `test_sse_error_matches_golden`：

- `fake_run` 抛 `RuntimeError("boom")`；
- runner 走通用异常分支，入队：

```python
{"type": "error", "message": "服务异常，请稍后重试。"}
```

- SSE 输出：

```
meta -> error{"message": "服务异常，请稍后重试。"} -> 结束
```

golden：

```
tests/golden/sse_error.json
```

## 3. 验证

```
docker exec ... python -m pytest tests/test_api_sse_golden.py -q
2 passed
```

## 4. 边界

- 只覆盖通用异常；未覆盖 HTTPException/ModelGatewayError 的 message 差异；
- **未覆盖 cancel**：当前 `CancelledError` 直接 re-raise，event_stream 可能一直等 queue，测试会挂起，先不写；
- message 文本被固化，改文案会触发 golden。

## 5. 下一刀

1. cancel 路径需要先补超时/终止事件，再加 golden；
2. HTTPException/ModelGatewayError 错误码契约；
3. 只读 DB 端点 golden；
4. 或继续 W6 前端。
