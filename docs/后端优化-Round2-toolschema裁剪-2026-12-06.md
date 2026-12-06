# 后端优化 Round 2：无附件裁剪 tool schema（2026-12-06）

## 1. 改动

`agent_runtime_v2._available_schemas`：

- 新增 `_ATTACHMENT_TOOL_NAMES`；
- 当 `has_attachments=False` 时不下发 5 个附件工具 schema：
  - attachment_describe
  - attachment_read_text
  - attachment_read_table
  - attachment_view_image
  - attachment_search

有附件时仍全部下发。

## 2. 规模变化

| 项 | 改前 | 改后 | 变化 |
|---|---:|---:|---:|
| tool 数 | 35 | 30 | -5 |
| tool schema 字符 | 12,383 | 10,595 | **-14.4%** |
| prompt tokens（同 prompt） | **5,357** | **4,758** | **-11.2%** |

prompt tokens 是 provider 返回的真实 usage，不是估算。

## 3. 延迟

同一句“只回复OK”三次：

```
RUN1 wall 2351.9ms, elapsed 2183ms
RUN2 wall  693.9ms, elapsed  562ms
RUN3 wall  668.0ms, elapsed  539ms
```

解释：

- RUN1 是冷启动/首次；
- RUN2/3 明显更快，但基线只有一次冷启动（2438.6ms），没有 warm baseline；
- 不能把 **2438→668ms** 全归因 schema 裁剪；
- 全链路延迟收益标 **INCONCLUSIVE**。

后续 Round 4 做了模型层 warm A/B：

```
全量 35 tools p50 776.9ms
裁剪 30 tools p50 682.9ms
约 -12.1%
```

因此：模型阶段有方向一致的约 -12% 收益；全链路未隔离 A/B，仍不外推。

## 4. 正确性

```
tests.test_agent_runtime_schema_trim: 2/2 OK
```

覆盖：

- 无附件：附件工具不出现；
- 有附件：附件工具全部出现；
- proposal/knowledge 等核心工具保留。

三副本已重启，health 200。

前端消费端：

- 响应字段未删除；
- 仍返回 reply/run_meta/usage/cards 等；
- 没有前端改动。

## 5. 未验证

- warm baseline 对照（需要 old config A/B）；
- 附件真实请求仍能读附件（只有 schema 单测）；
- 其他 tool schema 继续裁剪的收益；
- 长上下文/工具链。

## 6. 下一步

1. 做 warm baseline A/B，确认延迟是否真降；
2. 评估 system prompt（2,380 chars）和更多 tool schema 压缩；
3. 读接口 70/43ms 的查询/序列化；
4. 不调 buffer pool / 副本，除非 S-loop 证明。
