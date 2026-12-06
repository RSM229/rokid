# W9-B5：search 返回 entity-id，knowledge_read 优先 entity / fallback path（2026-12-07）

## 1. 目标

在不破坏旧 `source_id` 的前提下：

- search 结果同时返回 `source_entity_id`；
- `knowledge_read` 优先按 entity-id 读；
- entity 读失败时 fallback 到原 `source_id` path；
- 未映射来源仍可读。

## 2. 改动

### rag_index

- `_get_entries` 行增加 `source_entity_id`；
- `search` 结果增加 `source_entity_id`（保留 `source_id`）。

### agent_tools_read._knowledge_read

- 接受 `source_id` 或 `source_entity_id`/`entity_id`；
- 有 entity-id：先 `read_source_by_entity`；
- 失败且存在 source_id：`read_source` fallback；
- 返回 citations/data 同时带 `source_id` 与 `source_entity_id`；
- 权限检查仍按 doc.kb_id。

### 工具 schema

`knowledge_read` 的 params 增加：

```text
source_entity_id：可选，knowledge_search 返回的实体 id；优先用它读取
```

## 3. 验证

新增 `test_knowledge_entity_read.py`：

- entity-id 优先，`read_source` 不被调用；
- entity 读失败时 fallback path 被调用。

回归：

```
test_knowledge_entity_read.py
test_kb_search.py
test_knowledge_runtime_tools.py
32 passed

test_agent_runtime_schema_trim.py
7 passed
```

影子对比（W9-B4）：

```
sample=40 matched=40 mismatched=0 missing=0
```

生产：

```
health=200
```

## 4. 边界

- 只对 `knowledge_doc` 有 entity-read；work_record/document/note 不走 `read_source`；
- 298 条未映射 knowledge_doc 走 source_id fallback；
- severe_defect 仍是外部 id；
- search 仍优先/保留 source_id，未删旧字段；
- 没有全量影子，只 40 样本。

## 5. 下一刀

1. 扩大 entity-read 影子样本到全量 mapped knowledge_doc；
2. 对 fallback 路径做错误率统计；
3. 通过后，把 `knowledge_read` 默认读 entity，path 仅兜底；
4. 再评估是否移除 search 的 source_id 依赖；
5. 不碰 severe_defect 直到决定映射表。
