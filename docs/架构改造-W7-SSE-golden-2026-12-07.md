# W7 第二刀：SSE 契约 golden（2026-12-07）

## 1. 目标

固化 runtime 流式入口的**事件顺序与每类事件的 data key 集合**，不固化
request_id/文本等 volatile 值。

## 2. 实现

`tests/test_api_sse_golden.py`：

- 复用 stream 测试的 stub：`fake_scope/fake_run/fake_save`；
- 解析 SSE `event:` / `data:`；
- 归一化为：

```json
{"event": "meta", "runtime": "v2", "keys": [...]}
{"event": "reasoning", "keys": [...]}
{"event": "answer", "keys": [...]}
{"event": "done", "keys": [...]}
```

golden：

```
tests/golden/sse_chat.json
```

当前值：

```text
meta      keys = conversation_id/request_id/runtime
reasoning keys = text/type
answer    keys = text/type
done      keys = actions/cards/kind/reply/request_id
```

## 3. 验证

```
docker exec ... python -m pytest tests/test_api_sse_golden.py -q
1 passed
```

生成/更新同 API golden：

```bash
UPDATE_GOLDEN=1 python -m pytest tests/test_api_sse_golden.py
```

## 4. 价值

- 事件顺序变化会立刻失败；
- 新增/删除事件字段会触发 golden diff；
- 不依赖真实模型/DB。

## 5. 边界

- 只断言 key/顺序，不断言文本值；
- fake_run 不覆盖真实模型分支；
- 尚未覆盖 error/cancel 事件；
- 仍是容器内测试，无 CI。

## 6. 下一刀

1. 增加 error/cancel SSE golden；
2. 选一个只读 DB 端点做 golden（conversations 列表）；
3. 扩到 form-doc/task 写路径；
4. 或进入 W6 前端。
