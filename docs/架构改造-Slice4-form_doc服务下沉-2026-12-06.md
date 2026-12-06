# 架构改造 Slice 4：form_doc 生成服务下沉（2026-12-06）

## 1. 目标

消掉最后一条 Agent 工具反向依赖：

```
app.services.agent_tools -> app.routers.form_doc
```

## 2. 搬迁内容

从 `routers/form_doc.py` 整体搬到
`app/services/form_doc_service.py`：

- `_record_attach_photos`（153–186）
- `_record_extracted_fields`（189–214）
- `_legacy_watermark_fields`（217–271）
- `_strip_pending_markers`（274–288）
- `_content_from_record`（291–489）
- `_record_doc_title`（492–498）
- `_record_business_date`（501–509）
- `generate_form_from_record`（512–676）

router 保留同名 import alias：

```python
from app.services.form_doc_service import (
    _content_from_record,
    _record_attach_photos,
    _record_doc_title,
    generate_form_from_record,
)
```

这样：

- endpoint 仍调用 `generate_form_from_record`；
- `work_record.py` 仍从 `app.routers.form_doc` import；
- `test_share_work_record` 对 `app.routers.form_doc.generate_form_from_record`
  的 patch 仍有效；
- `agent_tools` 改为从 service import。

## 3. 规模

```
form_doc.py        1081 → 565 行
form_doc_service.py 新增 551 行
```

## 4. 测试与基线

`tests/test_form_doc_flow.py + test_share_work_record.py`：

```
16 passed, 3 failed
```

3 个失败：

- `test_xunshi_template_without_signoff_anchor_gets_signature_at_tail`
- `test_generate_agent_record_keeps_watermark_identity_and_ignores_instruction_as_problem`
- `test_generate_pangzhan_keeps_units_inspector_and_conclusion`

**已做基线对照**：`git stash` 还原 form_doc/agent_tools 后，同样这 3 个失败。
因此不是本次搬迁引入；属于模板/环境基线问题。

## 5. 依赖门禁

```
service_to_router=5   # 8 → 7 → 6 → 5
```

已消掉：

```
agent_tools -> routers.form_doc
```

剩余：

```
agent_attachment_service -> routers.media
agent_read_tools         -> routers.knowledge_base
agent_refs               -> routers.knowledge_base
notification             -> routers.ws
watermark_service        -> routers.ws
```

## 6. 环变化

4 模块环从：

```
routers.form_doc + agent_form_requirements + agent_review_plan + agent_tools
```

变为：

```
form_doc_service + agent_form_requirements + agent_review_plan + agent_tools
```

方向更正确（不再 router 参与），但**环仍在**；本轮不宣称破环，只消反向边。

## 7. 风险

- `work_record.py` 仍依赖 router alias，后续 router 拆分时要保持导出；
- 3 个基线模板失败未处理；
- `_content_from_record` 约 200 行，后续应进一步拆成 field builders，但本轮只 move-only。

## 8. 下一步

1. 处理剩余 5 条 service→router 边；
2. 破 4 模块 service 环；
3. 再开始 tools 文件拆分。
