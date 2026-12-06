# W9-B：KbChunk source_entity_id expand/backfill（2026-12-07）

## 1. 原计划被证据推翻

原设计首选 `QualityHazard`：

- `officer_user_code/officer_user_name`
- `responsible_user_code`
- `responsible_enterprise_code`

只读统计结果：

```text
QualityHazard rows = 0
users_with_code = 0
organizations = 1
```

该表是空表/未使用表；先迁它没有业务价值。

按 Loop 治理动态调整：改选有真实数据、且绑定方式明显错误的 `kb_chunks`。

## 2. KbChunk 证据

```text
kb_chunks total = 5925
source_type:
  knowledge_doc  2070
  work_record    1970
  document       1353
  kg_checkpoint   212
  severe_defect   160
  kg_entity       156
  note              4
```

问题：

- `source_type='knowledge_doc'` 的 `source_id` 是**相对路径**：
  - `user_kb/12/document_216_r1.pdf`
  - `填写示例/安全监理日志-填写指引.docx`
- `knowledge_documents.path` 是绝对路径 `/app/知识库/...`；
- 直接用 `source_id = path` 匹配 **0/2070**；
- 用 `source_name = documents.name` 也 0；
- 说明这是路径/名字绑定，不是 ID。

## 3. 映射方案（已被修正）

### 第一次尝试：knowledge_doc 混用 documents.id / knowledge_documents.id

最初把：

- `user_kb/.../document_{id}` -> `documents.id`
- builtin 路径 -> `knowledge_documents.id`

这导致 **同一 `source_entity_id` 列混用两张表的 ID**，语义不唯一，不能切读。
影子审计发现后推翻。

### 修正：knowledge_doc 统一 knowledge_documents.id

`knowledge_documents` 里也有 411 个 user_kb 行，`path` 是绝对路径，但以相对
`source_id` 结尾：

```text
source_id:  user_kb/12/document_191_r1.pdf
d.path:     /app/知识库/user_kb/12/document_191_r1.pdf
```

因此统一：

```sql
JOIN knowledge_documents d ON d.path LIKE CONCAT('%', c.source_id)
```

歧义保护：同一 source_id 命中多行时保持 NULL（不随便选）。

匹配：

```text
1772 / 2070
```

### 其他类型

- `work_record`：`source_id = work_records.id`，1970/1970；
- `document`：`source_id = documents.id`，1353/1353；
- `note`：4/4；
- `kg_entity` / `kg_checkpoint`：`source_id = kg_entities.id`，156/156、212/212；
- `severe_defect`：外部 checklist id，暂不映射，保持 NULL。

## 4. 已执行的 expand（含纠正 + KG）

脚本：

```bash
python scripts/migrate_w9_kb_source_entity.py --dry-run
python scripts/migrate_w9_kb_source_entity.py --yes
```

纠正/KG 执行：

```text
reset knowledge_doc source_entity_id = 2070
backfilled knowledge_doc:suffix = 1772
backfilled kg_entity = 156
backfilled kg_checkpoint = 212
backfilled work_record = 0（已回填）
backfilled document = 0
backfilled note = 0
```

回填后：

```text
knowledge_doc 1772 / 2070
work_record   1970 / 1970
document      1353 / 1353
note             4 / 4
kg_entity       156 / 156
kg_checkpoint   212 / 212
```

合计解析：

```text
5467 / 5925（92.3%）
```

## 5. 边界与风险

- 只加 nullable `source_entity_id` + 索引；
- 保留 `source_id`，不改 API/读路径；
- 不删旧列、不改数据语义；
- `knowledge_doc` 仍有 298 条未解析（歧义/未登记路径）；
- `severe_defect` 160 条仍是外部 checklist id；
- 合计 458 条未解析（5925 - 5467）；
- 本刀时新 chunk 仍 NULL；后续 W9-B2 已做 rag_index dual-write；
- 回填只写新列，可回退（置空/后续切读前）。

## 6. 验证

```text
tests/test_kb_search.py
tests/test_work_record_application.py
14 passed（本刀时）
```

后续 W9-B2 修正测试后为 17 passed；详见
`docs/架构改造-W9B2-rag-index-dualwrite-2026-12-07.md`。

## 7. 下一刀

W9-B 第二阶段：

1. 改 `rag_index` 写入：计算/传入 `source_entity_id`；
2. 双写 `source_id + source_entity_id`；
3. 影子读对比；
4. KG 类型的映射（`kg_entity`/`kg_checkpoint`/`severe_defect`）；
5. 最后才切读/收缩旧列。

不在本刀改读路径，避免“ID 回填了但查询仍靠路径”的假完成。
