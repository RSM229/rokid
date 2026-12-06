# 架构改造 Slice 10：document_text 下沉，破 knowledge/rag 环（2026-12-06）

## 1. 目标

破 2 模块环：

```
knowledge_service -> rag_index
rag_index -> knowledge_service
```

`rag_index` 只反向依赖 knowledge_service 的三个 Path 抽取器。

## 2. 改动

从 `knowledge_service.py` 搬到 `app/services/document_text.py`：

- `_CHECKBOX`
- `sanitize_display_text`
- `_extract_docx_text`
- `_extract_xlsx_text`
- `_extract_xlsx_via_openpyxl`
- `_extract_xlsx_via_zip`
- `_extract_pdf_text`

knowledge_service 保留 import alias（旧调用/测试不变）；
rag_index 改为从 `document_text` import。

## 3. 规模

```
knowledge_service.py 525 → 407 行
document_text.py 新增约 140 行
```

## 4. 验证

```
tests/test_kb_search.py
tests/test_rag_userkb_orphan.py

15 passed, 2 failed
```

2 个失败：

- `test_orphan_user_kb_file_is_skipped`
- `test_registered_user_kb_file_is_indexed_with_own_kb`

`git stash` 还原 knowledge_service/rag_index 后，同样 2 个失败；
失败点是 rag_index 读 `doc.filename`，测试对象是 SimpleNamespace 缺字段，
属于既有测试/代码不一致，不是本轮搬迁引入。

## 5. 依赖门禁

```
service_to_router=0
cycles=4   # 5 → 4
```

knowledge/rag 环消失。

剩余环：

```
54：app.db + models（基础层）
2：form_renderer/municipal_fillers
2：routers.auth/routers.project
2：daily_diary_service/period_report_service
```

## 6. 风险

- `document_text` 与 `document_extract` 职责接近，但一个是 Path/知识库，一个是 bytes/附件；
  后续可合并为 document 子模块，先保持 move-only；
- 2 个基线失败未修。

## 7. 下一步

1. auth/project 环；
2. daily/period 环；
3. form_renderer/municipal_fillers 环；
4. 再进入 tools 文件拆分。
