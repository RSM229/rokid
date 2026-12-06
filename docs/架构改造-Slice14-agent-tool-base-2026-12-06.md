# 架构改造 Slice 14：agent_tool_base 共享底座（2026-12-06）

## 1. 目标

tools 拆分的第一步：先把共享底座从 5800 行 `agent_tools.py` 抽出，
否则 read tools 拆出去后会反向 import 大文件。

## 2. 搬迁内容

新建 `app/services/agent_tool_base.py`：

- `ToolContext`
- `Handler`
- `ToolSpec`
- `ok` / `invalid`

`agent_tools.py` 保留 re-export：

```python
from app.services.agent_tool_base import (
    Handler, ToolContext, ToolSpec,
    invalid as _invalid, ok as _ok,
)
```

旧调用/测试 `agent_tools.ToolContext` / `ToolSpec` 不变。

## 3. 规模

```
agent_tools.py 5878 → 约 5831 行
agent_tool_base.py 新增约 50 行
```

## 4. 验证

```
tests/test_tool_output.py
tests/test_agent_runtime_schema_trim.py
tests/test_agent_item_plan.py
19 passed
health 200
```

## 5. 风险

- 抽取时残留的 `@dataclass` 装饰器曾误套到 `_cite`，已按行精确修正；
- 该问题 py_compile 不报，靠 import/测试发现；
- 后续拆 read tools 时应先加 import smoke test。

## 6. 下一步

1. 拆 read tools（从 `_query_*` / `_knowledge_*` 开始）；
2. 新 tools 模块从 `agent_tool_base` import ToolContext/ToolSpec；
3. registry 暂时留在 agent_tools，最后再抽。
