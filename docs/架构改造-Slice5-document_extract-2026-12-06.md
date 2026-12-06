# 架构改造 Slice 5：document_extract 下沉（2026-12-06）

## 1. 目标

消掉：

```
agent_attachment_service -> routers.media
```

并把 PDF/DOCX/XLSX 抽取从 router 抽成独立领域服务。

## 2. 搬迁内容

从 `routers/media.py` 搬到 `app/services/document_extract.py`：

- `MAX_XLSX_ROWS` / `MAX_PDF_PAGES`
- `_extract_pdf_text`
- `_extract_docx_text`
- `_extract_plain_text`
- `_cell_text`
- `_detect_header_row`
- `_extract_xlsx_blocks`
- `_extract_pdf_blocks`

router 保留 import alias，`parse_document` 及旧测试
`from app.routers.media import _extract_*` 不变；
`agent_attachment_service` 改为从 service import。

## 3. 规模

```
media.py 1359 → 1186 行
document_extract.py 新增 195 行
```

## 4. 验证

容器测试快照较旧，先把三份测试同步进容器：

```
test_real_material_import.py
test_record_import_service.py
test_agent_attachment_service.py

12 passed, 3 skipped
```

## 5. 依赖门禁

```
service_to_router=4   # 5 → 4
cycles=7              # 8 → 7
```

已消掉：

```
agent_attachment_service -> routers.media
```

并且 `routers.media + agent_attachment_service` 的 2 模块环消失。

剩余：

```
agent_read_tools -> routers.knowledge_base
agent_refs       -> routers.knowledge_base
notification     -> routers.ws
watermark_service -> routers.ws
```

## 6. 风险

- `parse_document` 仍在 media router，依赖 service alias；
- 容器测试目录与 host 有快照差异，已临时同步测试；生产代码不受影响；
- 3 skipped 是测试依赖缺失，不是失败。

## 7. 下一步

1. 处理 knowledge_base 两条边（`_extract_text` / `_require_role`）；
2. 处理 ws 两条边（`broadcast_to_user`）；
3. 复查 service→router 0；
4. 再破 4 模块 service 环。
