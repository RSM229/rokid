# W7 第三刀：RAG 读取结果计数（2026-12-07）

## 1. 目标

补 W9-B7 留下的缺口：没有 entity-read / fallback / missing 指标。

## 2. 改动

新模块 `app/services/rag_read_metrics.py`：

- 进程内 `Counter`；
- `record(outcome)`；
- `snapshot()`；
- `reset()`。

outcomes：

```
entity    entity-read 成功
fallback  entity 失败后 path 成功
path      无 entity，直接 path 成功
missing   两种都失败
```

`agent_tools_read._knowledge_read` 记录：

- entity 读成功 -> `entity`；
- entity 失败 + path 成功 -> `fallback`；
- 无 entity + path 成功 -> `path`；
- 都失败 -> `missing`。

不改变返回内容。

## 3. 验证

新增 `test_rag_read_metrics.py`：

- 四种结果各一例；
- 断言 snapshot 计数。

组合：

```
test_rag_read_metrics.py
test_knowledge_entity_read.py

7 passed
health=200
cycles=0
```

## 4. 边界

- 进程内计数，不是 Prometheus/持久指标；
- 没有 HTTP 暴露 `/metrics`；
- 多 worker 各自计数，不做聚合；
- 只覆盖 knowledge_read，不覆盖 search。

## 5. 下一刀

1. 把 snapshot 接入健康/诊断端点或日志周期输出；
2. error/cancel SSE golden；
3. 只读 DB 端点 golden；
4. 或继续 W6 前端。
