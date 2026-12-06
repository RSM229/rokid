# 架构改造 Slice 13：docx_cells 下沉，业务环归零（2026-12-06）

## 1. 目标

破最后一个业务 2 模块环：

```
form_renderer -> municipal_fillers
municipal_fillers -> form_renderer
```

## 2. 改动

把 form_renderer 的底层 docx 单元格/段落 helper 层下沉到
`app/services/docx_cells.py`：

- 45–522 的 helper 层（约 478 行）；
- 后续补搬 `_fill_signature_inline`；
- 后续补搬 `_insert_after_text`。

form_renderer 保留 import alias；municipal_fillers 改为从 `docx_cells`
import 六个 helper。

## 3. 依赖门禁

```
service_to_router=0
cycles=1
```

仅剩：

```
54 模块：app.db + models（基础层）
```

所有业务/路由之间的 2/4 模块环已消失。

## 4. 验证

```
tests/test_form_doc_flow.py
11 passed, 3 failed（既有基线）

tests/test_share_work_record.py
5 passed
```

3 个 form_doc_flow 失败此前已用 `git stash` 确认是模板/环境基线问题。

## 5. 风险

- docx_cells 与 form_renderer 职责边界较细，但 helper 是纯 docx 操作；
- `_fill_signature_inline` / `_insert_after_text` 是补搬的，已通过 form_doc_flow；
- 54 模块基础层环仍未处理，不能和业务拆分混在一刀。

## 6. 下一步

1. 对 54 模块基础层环做源码级证据（`app.db` ↔ models）；
2. 再进入 tools 文件拆分（registry/read 优先）；
3. 不把“cycles=1”当全部完成，基础层环仍是架构债。
