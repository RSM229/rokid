# W9-B4：knowledge_doc entity-read 影子验证（2026-12-07）

## 1. 目标

在切读前验证：

- 能否用 `knowledge_documents.id` 解析回原相对路径；
- entity-read 与 path-read 是否返回同一正文/名称/分块数；
- 不改变现有 `read_source(source_id)` API。

## 2. 改动

`rag_index` 新增：

```python
def _relative_kb_path(path, root=None) -> str | None
def read_source_by_entity(entity_id, *, max_chars=8000) -> dict | None
```

- `read_source_by_entity` 用 `KnowledgeDocument.id` 取 path；
- 经 `_relative_kb_path` 转相对路径；
- 复用原 `read_source`，保留旧 API；
- 返回值附带 `source_entity_id`。

## 3. 验证

### 路径 helper

```
tests/test_rag_entity_read.py
3 passed
```

覆盖：

- 绝对路径在知识库根内 -> 相对路径；
- 已是相对路径 -> 原样；
- 根外路径 -> None。

### 影子对比

脚本 `scripts/w9_entity_read_shadow.py`：

- 抽样 40 个 knowledge_doc mapped 行；
- `read_source(source_id)` vs `read_source_by_entity(entity_id)`；
- 比较正文/名称/分块数。

结果：

```text
sample=40 matched=40 mismatched=0 missing=0
```

## 4. 结论

- mapped knowledge_doc 的 entity-read 与 path-read 一致；
- 可以作为下一步 read fallback 的依据；
- **仍未切读**：search 仍返回 source_id，`knowledge_read` 仍走 path；
- 298 条未映射 knowledge_doc 仍需 fallback。

## 5. 风险

- 仅抽样 40，不是全量；
- `knowledge_base_path` 变更会让 `_relative_kb_path` 失效；
- 软删文档返回 None；
- entity-read 仍经过 `_get_entries()` 缓存，缓存过期风险与原路径相同；
- 未做并发/权限对比。

## 6. 下一刀

1. search 结果增加 `source_entity_id`（保留 source_id）；
2. `knowledge_read` 优先 entity-id、失败 fallback path；
3. 扩大到更大样本/全量影子；
4. 通过后按类型切读；
5. 最后才收缩 source_id。
