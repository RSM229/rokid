# 架构改造 Slice 7：ws_hub 下沉，service→router 归零（2026-12-06）

## 1. 目标

消掉最后两条：

```
notification -> routers.ws
watermark_service -> routers.ws
```

## 2. 搬迁内容

从 `routers/ws.py` 下沉到 `app/services/ws_hub.py`：

- `_user_connections`
- `_project_users`
- `_register_connection`
- `_unregister_connection`
- `_send_ws`
- `broadcast_to_user`
- `broadcast_to_project`

router 保留 **同一对象 alias**：

```python
from app.services.ws_hub import (
    _project_users, _register_connection, _send_ws, _unregister_connection,
    _user_connections, broadcast_to_project, broadcast_to_user,
)
```

因此：

- `websocket_endpoint` 继续注册/注销；
- `test_ws_registry` 继续通过 `app.routers.ws._user_connections` 清空；
  alias 指向同一个 dict，不是拷贝；
- notification/watermark 改从 `ws_hub` import。

## 3. 规模

```
ws.py 229 → 129 行
ws_hub.py 新增 131 行
```

## 4. 验证

```
tests/test_ws_registry.py: 4 passed
```

说明：

- `test_watermark_prefill.py` 是独立脚本（`sys.exit`），不能与 pytest 混跑；
- `test_watermark_ocr.py` 在容器内因 Windows 字体路径（msyh.ttc）collection error，
  属于环境问题，不是本刀失败。

## 5. 依赖门禁

```
service_to_router=0   # 8 → 7 → 6 → 5 → 4 → 2 → 0
cycles=7
agent_endpoints=42
```

## 6. 当前剩余环

```
54 模块：app.db + models（基础层）
4 服务：agent_context/agent_fact_model/agent_item_plan/agent_request_plan
4 服务：agent_form_requirements/agent_review_plan/agent_tools/form_doc_service
2：form_renderer/municipal_fillers
2：routers.auth/routers.project
2：knowledge_service/rag_index
2：daily_diary_service/period_report_service
```

## 7. 风险

- WebSocket 连接池现在归属 service；router alias 保持兼容；
- 多 worker 连接池仍是进程内，不是跨副本共享（原状）；
- 4 模块 service 环仍未破；
- 全量测试未跑（基线/环境失败仍在）。

## 8. 下一步

1. 破 4 模块 service 环（先从 `agent_tools ↔ form_doc_service` 方向）；
2. 处理 auth/project 环；
3. 再进入 tools 文件拆分。
