# W7 基座：API golden（2026-12-07）

## 1. 目标

建立第一个可重复的 HTTP 契约 golden，覆盖**不依赖 DB 写入**的稳定端点：

- `GET /health`
- `GET /api/agent/tools`（override 登录依赖）

## 2. 实现

`tests/test_api_golden.py`：

- `app.dependency_overrides[get_current_user] = lambda: FakeUser()`
- `FakeUser.has_permission` 恒 True；
- health 断言完整 dict；
- agent tools 快照完整 JSON（count/tools/capabilities/skills）。

快照：

```
tests/golden/agent_tools.json
size ≈ 55 KB
count=46 tools
```

生成/更新：

```bash
UPDATE_GOLDEN=1 python -m pytest tests/test_api_golden.py
```

正常模式缺少 golden 会失败，不会静默自更新。

## 3. 验证

```
docker exec ... python -m pytest tests/test_api_golden.py -q
2 passed
```

## 4. 价值

- 第一次把“工具合同”固化成可 diff 的快照；
- 后续 W4/W5 改工具 schema 时，会立刻看到 golden diff；
- 不依赖真实 DB/登录/模型网关。

## 5. 边界

- 只覆盖无 DB 端点，尚未覆盖写 API；
- 不是 SSE golden；
- 工具描述文案变更会触发 golden 更新，需要人工确认；
- 没有 CI 自动跑（当前项目测试在容器内执行）。

## 6. 下一刀

1. 增加 SSE 事件序列 golden（meta/reasoning/answer/done）；
2. 选一个只读 DB 端点（如 conversations 列表）做 golden；
3. 再扩到 form-doc/task 的写路径。
