# 后端优化 Round 12：Agent profile/context 选择修复（2026-12-06）

## 1. 问题

`agent_runtime_v2.run` 之前直接用请求里的 `provider/model` 选 profile：

```python
model_profile = profile_for(provider, model)
context_budget = default_budget(provider, model)
```

但前端/API 请求经常不带 `model`，此时：

- profile 落到 default：**context 131072 / max_concurrency 4**；
- 实际默认 LLM 配置是 `deepseek-v4.1-flash`（1M context）；
- run_meta 一直显示 `context_window=131072`，ratio 4.09%。

这不是模型容量，也不是 DB，是 profile 解析错位。

## 2. 修复

请求未带 `model` 时，先读运行时 `llm` 配置，用实际 `model_id/provider` 选 profile：

```python
profile_model = runtime_config.model_id
profile_provider = runtime_config.provider
model_profile = profile_for(profile_provider, profile_model)
context_budget = default_budget(profile_provider, profile_model)
```

模型调用仍使用原 provider/model 参数，避免触发 provider override 到未配置的 Bailian。

## 3. 验证

同一句“只回复OK”：

```
改前：context_window 131072, ratio 4.09%
改后：context_window 1048576, ratio 0.45%
prompt_tokens 4758
reply OK
health 200
```

测试：

```
tests.test_agent_runtime_schema_trim + tests.test_agent_conversation_history
Ran 10 tests
OK
```

三副本已重启。

## 4. 判定

- 这是 **profile/context 正确性修复**；
- 长会话不会再在 128K 被提前压缩；
- 当前默认模型仍是本地端点，profile max_concurrency=4；
- 并发能力没有因此提高；
- 官方 32 并发仍需官方 key/config，当前 key 401。

## 5. 未验证

- 长上下文实际压缩行为；
- 官方 config 下的 profile 解析（需要官方 key）；
- 并发/延迟收益；
- 前端长会话体验。

## 6. 提交

见本轮 commit。
