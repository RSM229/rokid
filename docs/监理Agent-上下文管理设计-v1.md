# 监理 Agent 上下文管理设计 v1（DSH / Codex 源码对齐）

> 状态：设计稿。先设计后开发；每条结论标证据来源。  
> 证据等级：**[S]** 源码；**[M]** 实测；**[J]** 取舍；**[I]** INCONCLUSIVE。

---

## 0. 结论

我们不是“完全没有上下文管理”，而是只有一套**字符阈值 + 截断拼接摘要**：

- 阈值：80 个事件或 12,000 字符；
- 摘要：每条只取前 160 字，总长 1,800 字；
- 压缩：遮蔽 `seq >= 1` 的全部 surface；
- 模型回读：摘要又被截到 600 字；
- 没有 token 预算、没有保留尾部、没有工具结果剪枝、没有溢出恢复。

这套机制在“短会话”能跑，但在 32 次工具调用、每次工具结果 8,000 字符时，当前轮消息可累积到约 256,000 字符；它既不计 token，也不在轮内触发压缩，更没有溢出恢复。

v1 的目标：

1. **按模型上下文窗口做预算**，不是按事件条数；
2. **保留最近尾部原文**，不把最近任务压没；
3. **先剪工具结果，再摘要**，保留 spill/handle；
4. **结构化 checkpoint**，保留目标、字段、证据、待办、下一步；
5. **压缩事务 + 溢出恢复**，失败不破坏历史；
6. **压缩对用户可见**，token/上下文可解释；
7. 不靠“请简短一点”这种脆弱提示词。

---

## 1. 当前实现源码审计

### 1.1 触发条件

`cloud-backend/app/config.py:189-196`：

```python
agent_runtime_max_tool_calls = 32
agent_runtime_max_wall_seconds = 300
agent_runtime_max_output_tokens = 8192
agent_runtime_compact_events = 80
agent_runtime_compact_chars = 12000
agent_runtime_compact_summary_chars = 1800
```

`agent_session_events.py:192-201`：

```python
def needs_compact(events, *, event_threshold=80, char_threshold=12000):
    if len(events) >= event_threshold:
        return True
    surface = derive_surface(events, limit=200)
    return sum(len(str(item.get("text") or "")) for item in surface) >= char_threshold
```

问题：

- 统计的是**事件条数/可见文本字符**，不是 prompt token；
- 不包含 system prompt、skills、工具 schema（当前 schema 约 11k 字符）；
- 只在**每轮开始前**检查，轮内 32 次工具调用不会触发；
- 12,000 字符按 DSH 的 4 chars/token 只是约 3,000 token，远低于真实窗口压力。

### 1.2 摘要质量

`agent_session_events.py:204-214`：

```python
for item in surface:
    text = ...
    parts.append(f"{role}: {text[:160]}")
summary = "【会话压缩摘要（原文事件仍保留）】" + "；".join(parts)
return summary[:max_chars]  # 1800
```

问题：

- 每条只保留前 160 字，后面的字段、日期、编号、结论全部丢；
- 不是结构化 checkpoint，不能保证“目标/已确认事实/待办/下一步”；
- 没有模型摘要，也没有摘要质量校验；
- 摘要里没有工具证据索引/spill 引用。

### 1.3 摘要回读又被截断

`derive_surface`（`agent_session_events.py:112-119`）：

```python
summary = str(...)
surface.append({"text": summary[:600], ...})
```

摘要存 1,800 字，模型只看到 600 字，**三分之二丢失**。这是确定的源码缺陷。

### 1.4 压缩范围

`compact_session`（`agent_session_events.py:260-288`）：

```python
shadowed = [event.seq for event in events
            if event.seq >= shadow_from
            and (event.type in SURFACE_TYPES or event.type == "context/inject")]
...
data={"summary": summary[:2000], "shadowed_seqs": shadowed}
```

问题：

- `shadow_from=1`，遮蔽全部旧 surface，没有“保留最近尾部”；
- 不保证 assistant tool_call / tool_result 成对；
- 没有 token before/after、trigger、model、usage 审计字段；
- 没有压缩事务失败回滚（先写 summary 再遮蔽，摘要失败时无事务）。

### 1.5 工具结果与轮内增长

- 工具输出预算：`tool_output.MAX_DEFAULT=8000` 字符/结果；
- 但 runtime 追加 tool message 时又 `json.dumps(result)[:12000]`，**实际上限是 12,000 字符/结果**；
- 最大工具调用：32；
- 当前轮 `messages` 会追加每次工具结果，**没有 token 预算检查**；
- 粗略上限：32 × 12,000 = 384,000 字符；按 2–4 chars/token 约 96k–192k token，足以打爆多数上下文窗口。
- `derive_messages(..., limit=60)` 只限制历史条数，不限制 token。

### 1.6 缺失能力

- 模型上下文窗口：没有 `context_window` 配置，P3 只能显示 tokens，不能显示百分比；
- 溢出恢复：没有捕获 provider 的 context-window-exceeded 并压缩重试；
- 工具结果剪枝：没有；
- 摘要缓存复用：没有；
- 压缩可见性：没有 UI 事件/审计展示。

### 1.7 已有的实测压力

P3 的真实 usage 探针（简单“记录工作”请求）：

```
prompt_tokens_total=17,712
context_tokens=6,234
steps=3
```

这只是 3 步、少量工具的结果；system/skills/tools 已经占了几千 token。当前 12,000 字符阈值只统计 surface 文本，不统计这些固定开销，因此触发会偏晚。

---

## 2. DSH 的做法（源码）

### 2.1 容量归适配器，策略归压缩插件

DSH 的架构笔记 `2026-07-20-routed-model-context-and-compaction-policy.zh.md`：

- 适配器 `resolveModel()` 返回精确路由元数据，`context.contextWindow` 是权威容量；
- 压缩插件不复制模型注册表；
- 同一模型 id 在不同 provider 可有不同容量；
- 没有容量时，自动压缩只警告一次，保留完整历史。

可迁移结论：**上下文窗口必须按“provider + model”配置，不能全局写 128k。**

### 2.2 阈值公式

`compaction-basic/src/config.ts:191-197`：

```ts
thresholdTokens = floor(min(
  contextWindow * thresholdRatio,          // 默认 0.8
  contextWindow - reservedCompletionTokens - headroomTokens
))
retainTokens = floor((contextWindow - reservedCompletionTokens) * retainRatio) // 默认 0.16
```

默认：

- `thresholdRatio = 0.8`
- `retainRatio = 0.16`
- `headroomTokens = 65,536`
- `maxTokens = headroomTokens`
- `compactionRetries = 1`
- `maxOverflowRetries = 1`

要求 `retainTokens < thresholdTokens`，否则加载失败。

可迁移结论：**触发阈值同时受“窗口比例”和“输出预留 + 余量”约束**；保留尾部独立按消息预算缩放。

### 2.3 Token 计量

`token-meter/src/estimate.ts:12-24`：

```ts
const CHARS_PER_TOKEN = 4
const BLOCK_OVERHEAD = 4
const ROLE_OVERHEAD = 4
```

按内容块估算，工具调用按 name+arguments，system 按文本密度；计量是**模型无关**的，容量由适配器提供。

可迁移结论：没有精确 tokenizer 时，用固定密度 + 结构开销；但要与 provider usage 锚点校准。

### 2.4 保留尾部 + 工具配对

`compaction-basic/src/region.ts:118-156`：

- 从尾部向前累加 token，直到达到 `retainTokens`；
- 保留边界必须 `toolPairingBalancedBefore`，不能拆开 assistant tool_call 与 tool_result；
- 不压缩 system head。

可迁移结论：**压缩范围从最老开始，保留最近尾部，工具调用/结果必须成对。**

### 2.5 先剪工具结果，再摘要

`compaction-basic/src/index.ts:374-380`：

```ts
if (prune !== undefined) {
  prune.pruneSession(agent.session)
  measurement = meter.measure(...)
}
if (measurement.totalTokens < spec.thresholdTokens) return null
```

如果剪枝已经把压力降下来，就不调用摘要模型。

可迁移结论：**工具结果是第一优先级可压缩对象；摘要模型是第二优先级。**

### 2.6 结构化 checkpoint

`compaction-basic/src/summarizer.ts:35-70` 要求固定 Markdown 结构：

```
## Primary Request and Intent
## Key Technical Concepts
## Files and Code
## Errors and Fixes
## Pending Jobs
## Current Work
## Next Step
## Critical Context
```

规则：

- 保留精确路径、命令、错误串、标识符、数值、函数签名；
- 保留用户反馈/纠正；
- 不提及“压缩”这件事；
- 如果已有旧 checkpoint，合并旧事实、丢弃过期事实，不原样复制。

`frameSummary`（同文件 186-192）用固定 preamble + `<compacted-summary>` 包裹，让摘要成为“已确立背景”。

### 2.7 前缀缓存复用

`summarizer.ts:28-34`、`80-87`：

- 摘要调用复用会话自己的 system prompt、tools、前导消息；
- 压缩指令作为**最后一条 user message** 追加；
- 这样辅助调用是上一次请求的前缀，能复用 provider KV cache。

可迁移结论：不要用独立的“摘要 system prompt”另起请求，否则缓存全失效。

### 2.8 溢出恢复

DSH 笔记 `2026-07-10-after-call-compaction-pressure-and-overflow-recovery.zh.md`：

- provider 规范化 `CONTEXT_WINDOW_EXCEEDED`；
- 溢出时绕过普通阈值，先剪枝，再选最大平衡范围摘要；
- 最多重试 1 次；
- 只有“模型可见 surface generation 增加”才允许重试；
- 失败保留原始 provider 错误。

可迁移结论：**溢出恢复必须证明“确实压缩了”，不能盲目重试。**

### 2.9 压缩事务

`region.ts:174-240`：

- `compaction/start` 是持久锁；
- 摘要成功后才提交替换；
- 失败写 `compaction/end(error)`；
- 选择范围与提交之间校验 surface 未变化。

可迁移结论：**先摘要、后遮蔽；失败不能破坏旧历史。**

---

## 3. Codex 的做法（源码）

### 3.1 窗口状态与触发

`codex-rs/core/src/session/context_window.rs:61-120`：

- `active_context_tokens = sess.get_total_token_usage()`
- 支持两种 scope：
  - `Total`：全部 active tokens 对比 `auto_compact_token_limit`
  - `BodyAfterPrefix`：只统计首次请求后的增量，用 server usage 的 prefill 做基线
- `full_context_window_limit = context_window * effective_context_window_percent / 100`
- `base_window_tokens_remaining = min(scope_remaining, full_window_remaining)`
- fallback buffer：`auto_compact_fallback_buffer_tokens`
- `token_limit_reached` 或 `full_context_window_limit_reached` 触发

可迁移结论：**触发要区分“总上下文”与“本轮增量”，并保留输出/回退余量。**

### 3.2 压缩后的历史保留

`compact.rs:733-859`：

- `retained_client_items(...)` 保留 always-retained 项；
- 用户消息按 **20,000 token** 上限从最近往前保留；
- 摘要作为最后一条 `CompactionSummary`；
- 初始上下文插在“最后一条真实 user/agent/retained tool output”之前；
- 摘要前缀固定 `SUMMARY_PREFIX`（`prompts/templates/compact/summary_prefix.md`）。

可迁移结论：**压缩不是“只留摘要”，而是“摘要 + 最近用户消息 + 必保留工具输出”。**

### 3.3 溢出恢复

`compact.rs:359-368`：

- 压缩调用本身遇到 `ContextWindowExceeded`，从最老历史逐条删除，保留最近；
- 重试计数重置；
- 仍超限则返回原始错误。

可迁移结论：**压缩输入本身也可能超限，需要“压缩的压缩”兜底。**

### 3.4 工具输出保留

`compact_retained_tool_outputs.rs:6-18`：

- 标记 `retain_across_windows` 的 standalone tool output 可在压缩后保留；
- 不是所有工具输出都值得保留。

可迁移结论：**保留“有跨轮价值”的工具结果（spill/handle/关键证据），不保留整段原始大文本。**

---

## 4. 两家优点 → 我们的取舍

| 维度 | DSH | Codex | 我们采用 |
|---|---|---|---|
| 容量 | 适配器权威 `contextWindow` | model_info 窗口 + 百分比 | 按 provider/model 配置 `context_window`；未知则不显示百分比 |
| 计量 | 固定密度 + 结构开销 | server usage + 估算 | provider `prompt_tokens` 锚点 + 增量字符估算 |
| 阈值 | `min(W×0.8, W−O−headroom)` | 总/增量 scope + fallback buffer | 同 DSH 公式；scope 先用 Total |
| 保留 | 尾部 token 比例 0.16 | 用户消息 20k + always-retained | 尾部 0.16 + 20k 用户上限 + 工具配对 |
| 剪枝 | 摘要前 prune | retained tool outputs | 先剪大工具结果，保留 spill/handle |
| 摘要 | 固定 8 段 schema | summary prefix | 监理领域 8 段 schema |
| 缓存 | 复用前缀 + 指令尾插 | summary prefix | 复用 system/tools/history 前缀 |
| 溢出 | 规范化错误 + 一次重试 + generation 证明 | 删除最老 + 重试 | 规范错误 + 强制压缩 + 一次重试 |
| 事务 | start/end + 稳定性校验 | replacement generation | `session/compact` 事务 + checkpoint_id |
| 可见性 | 压缩进度事件 | compaction item | runtime trace + 历史标记 |

---

## 5. 目标架构

```
AgentRuntime
  ├─ ContextBudget（provider/model 容量、输出预留、headroom）
  ├─ TokenMeter（provider 锚点 + 增量估算）
  ├─ ToolResultPruner（大结果 → head/tail + spill）
  ├─ CompactionSelector（尾部保留 + 工具配对）
  ├─ CheckpointSummarizer（结构化摘要 + 校验 + fallback）
  ├─ CompactionTransaction（session/compact，原子提交）
  └─ SurfaceProjector（摘要 + 保留尾部 → 模型消息）
```

### 5.1 ContextBudget

```python
@dataclass
class ContextBudget:
    provider: str
    model: str
    context_window: int | None
    output_reserve: int          # 默认 agent_runtime_max_output_tokens=8192
    headroom_tokens: int         # 默认 65536，可配置
    threshold_ratio: float       # 0.8
    retain_ratio: float          # 0.16
    summary_max_tokens: int      # 8192
    compaction_retries: int      # 1
    overflow_retries: int        # 1
```

无 `context_window`：

- 不做百分比；
- 用字符安全预算（当前 12k 字符）作为降级；
- `run_meta.context_window=null`，UI 只显示 tokens。

### 5.2 TokenMeter

优先级：

1. 最近一次 provider `prompt_tokens`（精确锚点）；
2. 自那之后新增消息的字符估算；
3. 没有锚点时，全量字符估算。

估算：

```
tokens = ceil(chars / chars_per_token) + blocks * 4 + messages * 4
```

- `chars_per_token` 默认 2（中文保守），可配置；
- 用 provider 锚点校准：`observed / estimated` 记录偏差；
- 偏差 > 25% 时告警，不静默。

为什么不直接用 4：DSH 的 4 是英文密度；中文/JSON 工具结果密度不同，4 会低估。

### 5.3 触发点

1. **每步模型返回后**：用 provider usage 更新 active context；
2. **工具结果全部返回后**：估算新增 delta；
3. **下一步模型调用前**：`projected >= threshold` → 压缩；
4. **provider 溢出**：强制压缩 + 一次重试。

不在轮首才检查；轮内工具循环也要检查。

### 5.4 工具结果剪枝

对每个 `tool/result`：

- 若 `content_tokens > max_tool_result_tokens`（默认 2,000）：
  - 保留 head N + tail N；
  - 保留 `spill_id` / `read_spill` 句柄；
  - 中间替换为 `[...omitted X chars; read_spill(id=...)]`；
- 不改 tool_call/tool_result 的配对；
- 不剪 `final`、`ask_user`、审批确认；
- 摘要中记录 spill 句柄，供后续需要时读取。

剪枝后重新计量；若低于阈值，**不调用摘要模型**。

### 5.5 选择压缩范围

从最老 surface 开始，保留：

- system head 永不压缩；
- 最近尾部 `retain_tokens = message_budget * 0.16`；
- 最近 20,000 token 的用户消息（Codex 规则）；
- 工具调用/结果成对；
- 当前用户消息永不压缩。

若无法形成安全范围：不压缩，记录 INCONCLUSIVE，返回明确错误/降级。

### 5.6 结构化摘要

摘要调用：

- 复用当前 system prompt、skills、tools schema、前导历史；
- 压缩指令作为最后一条 user message；
- `tool_choice="none"`，禁止摘要调用工具；
- `max_tokens=8192`；
- 用同一 provider/model，记录 usage；
- 若 `finish_reason=max_tokens` → 拒绝，不提交；
- 摘要为空/缺段 → 拒绝；
- 失败重试 1 次；
- 仍失败 → 确定性 fallback（明确标注 `summary_source=fallback`，只做事实拼接，不编造）。

监理领域 checkpoint schema：

```markdown
## 会话目标
## 项目与参与方
## 已确认事实（字段：值；来源）
## 已生成记录/草稿/审批
## 待补字段与未完成事项
## 工具证据索引（seq/spill/source）
## 用户约束与纠正
## 下一步
```

硬规则：

- 保留精确表号、日期、时间、数量、字段 canonical、记录 ID、审批 ID；
- 不把摘要当新事实；
- 不写“已创建/已完成”除非有工具回执；
- 不编造未出现的来源；
- 不输出图片。

### 5.7 压缩事务

`session/compact` payload：

```json
{
  "checkpoint_id": "cmp_...",
  "trigger": "pressure|overflow|manual",
  "summary": "...",
  "summary_source": "model|fallback",
  "shadowed_seqs": [1,2,3],
  "retained_seqs": [20,21,22],
  "token_before": 18200,
  "token_after": 6400,
  "context_window": 128000,
  "model": "deepseek-v4.1-flash-1017",
  "usage": {...},
  "version": 1
}
```

规则：

- 先摘要成功，再写 compact 事件；
- 失败不 shadow，旧历史不变；
- 同一 checkpoint_id 幂等；
- `derive_surface` 只应用最新有效 compact，摘要全文（不截 600）+ 保留尾部；
- 旧 compact 被新 compact 取代，不堆叠多份摘要。

### 5.8 溢出恢复

- 识别 provider context-window-exceeded（状态码/错误码/文本规范化）；
- 先 prune，再强制压缩（即使低于阈值）；
- 只重试 1 次；
- 重试前确认 compact 事件已提交（generation 增加）；
- 仍失败返回原始错误 + 已压缩审计，不无限重试。

### 5.9 UI 与历史

- runtime trace 新增事件：
  - `上下文压缩：18.2k → 6.4k tokens（保留最近 12 条）`
- `run_meta`：
  - `context_tokens`、`context_window`、`context_ratio`、`compacted`、`compaction_count`
- 历史恢复：
  - 展示原始对话（用户看到的完整记录）；
  - 模型 surface 用 checkpoint + 尾部；
  - 历史里显示“已压缩”标记，点击看摘要来源/时间。

---

## 6. 验收指标

| 指标 | 目标 | 测法 |
|---|---|---|
| 轮内 32 次工具调用 | 不溢出，触发压缩 | 合成 32×8000 字符 |
| 压缩后上下文 | ≤ threshold | token meter |
| 摘要保留字段 | 20/20 fixture 保留 ID/日期/表号 | fixture |
| 尾部保留 | 最近 N 条原文 + 工具配对 | 单测 |
| 无安全范围 | 不破坏历史，明确报错 | 单测 |
| 溢出恢复 | 1 次重试，失败保留原错 | 合成 provider error |
| 幂等 | 同 checkpoint 不重复 shadow | 重放 |
| 低压力 | 不压缩 | 阈值以下 |
| 计量误差 | 与 provider 锚点 ≤25% | 3 次对照 |
| UI | 压缩事件可见，ratio 仅已知窗口 | 页面 |
| 摘要失败 | fallback 不编造、标注来源 | 单测 |

---

## 7. 反驳与修正

### R1 “80 事件/12k 字符够用”

反证：当前 system+schema 约 11k 字符未计入；32×8k 工具结果可到 256k 字符；轮内不检查。  
修正：token 预算 + 每步检查。

### R2 “摘要只取前 160 字，够模型接上”

反证：字段、日期、编号、结论都在 160 字之后；摘要回读还截 600。  
修正：结构化摘要 + 全文回读。

### R3 “压缩就遮蔽全部旧历史，简单”

反证：最近任务/当前工具配对丢失；模型会重复问。  
修正：保留尾部 + 用户消息 + 工具配对。

### R4 “先摘要，失败就算了”

反证：摘要失败后 shadow 已写，历史不可恢复。  
修正：事务；摘要成功才提交。

### R5 “工具结果全部保留，摘要再说”

反证：工具结果是最大体积来源；摘要模型输入也可能超限。  
修正：先 prune，保留 spill/handle。

### R6 “用独立摘要 system prompt”

反证：前缀缓存失效，成本高；DSH 明确复用会话前缀。  
修正：复用 system/tools/history，指令尾插。

### R7 “摘要可以输出工具调用”

反证：摘要调用会执行工具，污染状态。  
修正：`tool_choice=none` + 只接受 text。

### R8 “上下文窗口统一按 128k”

反证：不同 provider/model 容量不同；仓库没有窗口配置。  
修正：按模型配置；未知不显示百分比。

### R9 “溢出就无限重试”

反证：无进展重试会烧钱且不恢复。  
修正：一次重试 + 证明 compact generation 增加。

### R10 “摘要越短越好”

反证：短摘要丢事实，后续会重复问/编造。  
修正：8 段 schema + 关键 ID + 长度上限 8192。

### R11 “原始思维链也塞进摘要”

反证：CoT 长、含不确定性、隐私风险；用户要的是可续接事实。  
修正：只摘事实/决策/证据/待办，不摘 raw reasoning。

### R12 “压缩只影响模型，不影响 UI 历史”

反证：用户看到的历史与模型 surface 不同，需解释。  
修正：UI 保留原文，显示压缩标记/摘要入口。

### R13 “字符估算不用校准”

反证：中文/JSON 密度与英文不同，4 chars/token 会低估。  
修正：provider 锚点 + 偏差告警 + 可配置密度。

### R14 “压缩是低频，不需要测试”

反证：压缩是长会话主路径；失败会丢上下文。  
修正：合成压力/溢出/幂等/摘要 fixture。

### R15 “手工压缩不需要”

反证：用户可能想主动释放上下文；调试也需要。  
修正：提供手动 compact 入口（P4）。

---

## 8. 开发计划

### P0 容量与计量

- `context_window` 配置（provider/model，可空）；
- TokenMeter（provider 锚点 + 字符估算 + 偏差）；
- 审计当前 prompt 组成（system/skills/tools/history/tool_results）；
- 验收：3 次 provider 对照，误差记录。

### P1 剪枝与尾部

- ToolResultPruner；
- 选择压缩范围（尾部 + 用户上限 + 工具配对）；
- 单测：32×8000 合成、配对不被拆。

### P2 结构化摘要与事务

- checkpoint schema；
- 摘要调用 + 校验 + fallback；
- `session/compact` 事务/幂等；
- 摘要全文回读（修 600 截断）。

### P3 Runtime 触发与溢出

- 每步后预算检查；
- provider 溢出识别 + 强制压缩 + 一次重试；
- runtime trace 事件。

### P4 UI / 历史 / 评测

- compact 标记、context ratio；
- 手动压缩；
- 真实会话回放；
- 页面回归。

---

## 9. INCONCLUSIVE

- 各模型真实 `context_window`：仓库无配置，需部署方提供；
- 中文 `chars_per_token`：未用 tokenizer 校准；
- 摘要质量：需人工/自动评测，不能只靠长度；
- provider 溢出错误格式：需按实际 provider 采样；
- 压缩延迟/P95：未测；
- 旧会话无 checkpoint：只降级，不伪造；
- UI 历史与模型 surface 的差异需要产品确认展示方式。

---

## 10. 设计完成判定

- [x] 现有实现逐项审计（阈值/摘要/遮蔽/回读）
- [x] DSH 源码机制（阈值/尾部/剪枝/摘要/缓存/溢出/事务）
- [x] Codex 源码机制（窗口状态/保留/溢出/工具输出）
- [x] 两家优点取舍表
- [x] 目标架构与数据契约
- [x] 触发/剪枝/摘要/事务/溢出/UI
- [x] 验收指标与 P0–P4
- [x] R1–R15 反驳
- [ ] 开发与实测（下一阶段）

---

## 11. 设计自检修正

| 初稿/假设 | 反证 | 修正 |
|---|---|---|
| “DSH 摘要默认 8192” | 当前 `config.ts:75-76` 是 `maxTokens = config.maxTokens ?? headroomTokens`，默认 65,536；8192 是旧笔记的值 | 本文明确：DSH 当前默认 65,536；我们选 8192，且可配置 |
| “chars_per_token=2 可用” | 未经 tokenizer/实测校准；中文、JSON 工具结果密度不同 | 标为提案值；必须用 provider 锚点校准，偏差 >25% 告警 |
| “headroom 65536 通用” | 小窗口（如 32k）下 `W−O−headroom` 可能 ≤0 | 启动时校验；预算非正则报配置错误，不静默降级 |
| “保留 0.16 + 20k 用户同时满足” | 两者可能超预算 | 优先级：当前用户消息 > 工具配对 > 最近用户 20k > 尾部比例；总和不得超 retain 预算 |
| “摘要 schema 照搬 DSH 编码 8 段” | 监理业务不是代码仓库；Files/Code 段无意义 | 改为项目/事实/记录/缺项/证据/约束/下一步 |
| “每步后压缩一定来得及” | 下一步 prompt 可能已超窗 | 在下一步请求前再次检查；溢出路径兜底 |
| “工具剪枝不影响证据” | 剪枝可能删除 claim 所需文本 | 只改模型 surface；原始事件/证据账本/展示不变；摘要记录 spill 句柄 |
