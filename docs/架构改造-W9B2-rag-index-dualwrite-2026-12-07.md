# W9-B 第二阶段：rag_index dual-write（2026-12-07）

## 1. 目标

让新写入的 `kb_chunks` 同时写：

- `source_id`（兼容旧路径/字符串）；
- `source_entity_id`（解析后的本地实体 ID）。

不切读、不删旧列。

## 2. 改动

`rag_index.index_source` 新增：

```python
source_entity_id: int | None = None
```

两个 `KbChunk(...)` 构造都写入该列。

采集器补 ID：

| source_type | source_entity_id |
|---|---|
| knowledge_doc | `KnowledgeDocument.id`（仅已登记文件；内置未登记文件为 None） |
| work_record | `WorkRecord.id` |
| document | `Document.id` |
| note | `Note.id` |
| kg_entity / kg_checkpoint | `KGEntity.id` |
| severe_defect | None（外部 checklist id 字符串） |

`build_all` 调用时传入 `source["source_entity_id"]`。

## 3. 已有数据 vs 新数据

- 生产已有 chunk 已由 W9-B expand 回填 4873/5925；
- 新写入 chunk 现在会 dual-write；
- 未变更来源会被 `source_hash` 跳过，不会自动补 ID；
- 如需全量补，需显式 rebuild/force。

## 4. 验证

```
tests/test_kb_search.py
tests/test_rag_userkb_orphan.py

17 passed
```

原先 `test_rag_userkb_orphan` 的 2 个失败是测试 helper 缺少真实模型字段
（`filename`/`id`）；已补 helper，并新增断言：

```python
source_entity_id == 42
```

不是放宽测试，而是让测试反映真实 `KnowledgeDocument`。

生产：

```
health=200
cycles=0
```

## 5. 风险/未完成

- 未切读：查询仍用 `source_id`；
- 内置未登记文档仍无 ID（需建立 knowledge_documents 登记或稳定业务键）；
- severe_defect 仍是外部 checklist id；
- KG 类型现在写 entity id，但与“来源文档 ID”语义不同，需要明确类型；
- 全量 rebuild 才会覆盖所有 skip 的旧 chunk；
- 没有影子读对比。

## 6. 下一刀

1. 影子读：按 `source_entity_id` 反查，与 `source_id` 结果对比；
2. 补齐 knowledge_doc/未登记/Severe/KG 的映射语义；
3. 切读；
4. 最后收缩 `source_id`（单独发布）。

不在本刀改读路径。
