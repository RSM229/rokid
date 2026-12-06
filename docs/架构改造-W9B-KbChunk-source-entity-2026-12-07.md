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

## 3. 映射方案

### user_kb 路径

`user_kb/{kb_id}/document_{document_id}_r{revision}.ext`

直接解析 `document_{id}` -> `documents.id`。

匹配：

```text
1384 / 1541
```

### builtin 知识库路径

`{目录}/{filename}` -> `knowledge_documents.filename + kb_id`。

匹配：

```text
165 / 457（实际回填 162）
```

### 其他类型

- `work_record`：`source_id = work_records.id`，1970/1970；
- `document`：`source_id = documents.id`，1353/1353；
- `note`：4/4；
- `kg_*` / `severe_defect`：暂不映射，保持 NULL。

## 4. 已执行的 expand

脚本：

```bash
python scripts/migrate_w9_kb_source_entity.py --dry-run
python scripts/migrate_w9_kb_source_entity.py --yes
```

实际执行：

```text
source_entity_id_exists = True
backfilled knowledge_doc:user_kb = 1384
backfilled knowledge_doc:builtin = 162
backfilled work_record = 1970
backfilled document = 1353
backfilled note = 4
```

回填后：

```text
knowledge_doc 1546 / 2070
work_record   1970 / 1970
document      1353 / 1353
note             4 / 4
kg_*              0 / 528
```

合计解析：

```text
4873 / 5925（82.3%）
```

## 5. 边界与风险

- 只加 nullable `source_entity_id` + 索引；
- 保留 `source_id`，不改 API/读路径；
- 不删旧列、不改数据语义；
- `knowledge_doc` 仍有 524 条未解析（builtin 295 + user_kb 157 等）；
- KG 类 528 条未解析；
- **新写入的 chunk 仍是 NULL**：`rag_index` 还没 dual-write；
- 回填只写新列，可回退（置空/后续切读前）。

## 6. 验证

```text
tests/test_kb_search.py
tests/test_work_record_application.py
14 passed
health=200
```

## 7. 下一刀

W9-B 第二阶段：

1. 改 `rag_index` 写入：计算/传入 `source_entity_id`；
2. 双写 `source_id + source_entity_id`；
3. 影子读对比；
4. KG 类型的映射（`kg_entity`/`kg_checkpoint`/`severe_defect`）；
5. 最后才切读/收缩旧列。

不在本刀改读路径，避免“ID 回填了但查询仍靠路径”的假完成。
