# 架构改造 Slice 20：registry 纯元数据下沉（2026-12-06）

## 1. 为什么没搬完整 registry

`TOOLS` 里的 `ToolSpec` 直接引用仍定义在 `agent_tools` 的 handler。
如果现在把整个 registry 搬到新模块，会形成：

```
agent_tools -> registry
registry -> agent_tools
```

所以本轮只搬 registry 的**纯元数据/纯函数**。

## 2. 搬迁内容

新建 `app/services/agent_tool_schema.py`：

- `_READ_TOOL_NAMES`
- `_LIMIT_TOOL_NAMES`
- `_TOOL_OUTPUT_SCHEMA`
- `catalog_for_prompt(tools)`（参数化，不再依赖 agent_tools 全局）
- `openai_tool_schema(spec)`

agent_tools：

- import 这些常量/函数；
- 保留 `catalog_for_prompt()` wrapper；
- `dispatch` / `TOOLS` / `TOOL_BY_NAME` 暂留。

## 3. 规模

```
agent_tools.py 5416 → 5369 行
agent_tool_schema.py 新增 70 行
```

累计：

```
agent_tools.py 5912 → 5369 行，约 -543 行
```

## 4. 验证

```
import smoke: ROUTES 47
tests/test_agent_runtime_schema_trim.py
tests/test_tool_output.py
11 passed
health 200
```

## 5. 依赖门禁

```
service_to_router=0
cycles=1（仅剩 54 模块基础层）
```

## 6. 风险

- `TOOLS`/`dispatch` 仍在大文件；
- 完整 registry 需要先把 handler 拆到模块，再抽 registry；
- `catalog_for_prompt` 保留 wrapper，外部调用不变。

## 7. 下一步

1. 拆 proposals/write 外围工具；
2. 等 handler 多数移出后，再搬完整 TOOLS/dispatch；
3. 不直接硬搬 registry，避免新环。
