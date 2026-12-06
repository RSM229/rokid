# 后端优化 Round 14：profile 4→16 + skill catalog 精简（2026-12-06）

## 1. 发现

### 1.1 local profile 过保守

本地端点（`http://100.126.198.2:8000/v1`）实测：

| 并发 | p50 | p95 | 错误 |
|---:|---:|---:|---:|
| 4 | 1,174ms | 1,189ms | 0 |
| 8 | 1,744ms | 2,135ms | 0 |
| 16 | 2,757ms | 4,128ms | 0 |

profile 原来 `max_concurrency=4`，人为把 16 并发压成 4 槽。

### 1.2 skill catalog 触发 provider 慢路径

直连同一函数、同 tools：

```
base prompt + 无 catalog：16 并发 p50 2.7s
base prompt + 完整 catalog：16 并发 p50 10.3s
base prompt + dummy 文本：16 并发 p50 2.7s
base prompt + 仅技能名：16 并发 p50 3.0s
```

完整 catalog 的 description/when_to_use（“监理工作记录整理/补齐字段/施工日报…”）会触发本地 provider 慢路径。

## 2. 改动

1. local profile：`max_concurrency 4 → 16`；
2. `agent_skills.catalog_for_prompt`：只下发技能名，正文/适用场景由 `skill_load` 返回；
3. 移除临时 DBG_MODEL 日志。

## 3. Agent 16 并发

改前：

```
p50 9,847ms
p95 17,342ms
```

改后（两轮）：

```
p50 5,660ms / 5,467ms
p95 16,820ms / 16,586ms
```

- p50 约 **-44%**；
- p95 仍约 16.6s，没有根治；
- 仍高于模型直连 16 并发 3.0s，说明 runtime/DB/provider 还有尾部；
- 不能宣称“16 并发已解决”。

## 4. 验证

```
tests.test_model_profiles
tests.test_agent_runtime_schema_trim
tests.test_agent_conversation_history
Ran 16 tests
OK
health 200
```

## 5. 风险

- skill catalog 只剩名字，模型发现技能需要多一次 `skill_load`；
- local profile 16 可能增加本地端点压力；
- p95 仍差，不适合宣称 SLA；
- 24/32 未复测。

## 6. 下一步

1. 复测 24/32 admission；
2. 定位 p95 尾部（provider 还是 DB）；
3. 评估技能名是否足够；
4. 不把 p50 改善当 SLA。
