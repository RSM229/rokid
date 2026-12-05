# 工作台 Agent 输出与运行态设计 v1（移动端，证据版）

> 状态：设计稿。先设计，后开发；开发阶段按本文件验收，设计可在开发 loop 中修正。
> 证据等级：**[M]** 本次实测；**[S]** 源码/文件；**[J]** 取舍；**[I]** INCONCLUSIVE。

---

## 0. 结论

当前问题不是“模型不会写”，而是三层断裂：

1. **渲染层**：`cleanMarkdown` 只做字符串清洗，不解析结构；表格/列表被压成管道符和纯文本。
2. **路径层**：只有 `addMessage` 走清洗，大量发送/恢复路径直接 `setData({messages})`，所以“有时候正常、有时候乱”。
3. **运行态层**：进度卡是硬编码文案 + 卡片 + 呼吸点；没有 token/缓存/步数/上下文遥测；真实工具步骤直到最近才写入 progress。

v1 的设计不是限制模型，而是：

- 后端输出 **Markdown 原稿 + usage/meta**；
- 前端用 **确定性 AST 解析 + 原生块渲染**，不依赖提示词；
- 运行态用 **排版化 trace**，不用卡片；
- 历史恢复 **从 Markdown 重放**，不存 HTML；
- token/缓存/步数/上下文 **只用实测数据**，拿不到就不假装。

---

## 1. 证据基线

### 1.1 格式问题有多普遍 [M]

最近 80 条 assistant 消息：

| 项 | 数量 | 占比 |
|---|---:|---:|
| 含表格（`|` 行） | 8 | 10.0% |
| 含标题（`#`） | 3 | 3.75% |
| 含列表（`-`/`1.`） | 14 | 17.5% |
| 长度 >1200 字 | 5 | 6.25% |

样例 6864 就是用户贴的监理日志表格：839 字、含 2 个表、多个列表。

### 1.2 渲染源码事实 [S]

- `utils/markdown.ts` 只有 50 行，函数名 `cleanMarkdown`：
  - 去代码围栏、反引号、`#`、`**`、列表符号、引用、链接；
  - **不解析表格**，只保留 `|` 和内容；
  - 不做分段、不做块级 AST。
- `pages/agent/index.wxml` 正文是：
  ```html
  <text class="bubble-text">{{item.text}}</text>
  ```
  没有 `rich-text`、没有表格组件。
- `cleanMarkdown` 只在 `addMessage` 调用一次（`index.ts:5664`）。
- 发送路径多处直接 `this.setData({ messages: [...messages, assistant] })`，绕过 `addMessage`。
- `historyMessageFromRemote` 直接返回 `raw.text`，恢复历史时也不清洗。

→ 同一段 Markdown，可能“发出来是清洗过的纯文本”，也可能“历史恢复是原始 Markdown”；表格在两种情况下都不会成为表格。

### 1.3 运行态源码事实 [S]

- 进度卡：`index.wxml:87-113`，`class="agent-progress"`；`index.wxss:631` 有白底、边框、阴影、圆角。
- **进度卡本身没有动画**；“呼吸点”来自加载态的 typing dots（`index.wxss` 的 `.dot` + `bounce`），不是进度卡。用户感知到的“点 + 呼吸”是这两层叠加。
- 标题是写死的：
  - `beginAgentProgress(..., '收到，我先看看附件里有什么')`
  - `beginAgentProgress(..., '收到，我先上传附件')`
  - `reportAgentProgress('attachment_upload', ..., '正在上传《...》')`
- runtime v2 之前不写 progress；目前已经补了真实 step/tool 事件：
  ```
  第 1 步：模型正在判断下一步
  第 1 步：模型选择 2 个工具
  正在执行工具：attachment_describe、session_search
  第 1 步：工具结果已返回
  ```
- 小程序没有使用 `/agent/runtime/chat/stream`；`reasoning_content` 不作为 UI 流展示。

### 1.4 token / cache / usage 实测 [M]

用生产同模型配置直接请求一次最小对话，provider 返回：

```json
{
  "prompt_tokens": 35,
  "total_tokens": 38,
  "completion_tokens": 3,
  "prompt_tokens_details": {
    "cached_tokens": 0,
    "image_tokens": 0,
    "text_tokens": 35
  },
  "completion_tokens_details": {"text_tokens": 2}
}
```

message 同时包含 `content`、`reasoning_content`、`role`。

当前 `model_gateway.chat_completion_message` 只返回 message，**丢弃 usage**；runtime 没有累计 token。

### 1.5 未知项 [I]

- 模型上下文窗口长度：仓库没有 `context_window` 配置，模型目录也没有该字段。
- tokenizer 与 char→token 比例：未测。
- 真机表格横向滚动体验：未测。
- 历史消息里 usage 是否存在：旧数据没有。

---

## 2. 问题定义

### D1 表格/列表不渲染

- 10% 消息含表格，17.5% 含列表；`<text>` 只能显示管道符。
- 后果：用户贴的 45×28 表模板变成 `| 填格位置 | 内容 |` 文本墙。

### D2 清洗路径不一致

- `addMessage` 清洗；直接 `setData` 不清洗；历史恢复不清洗。
- 后果：“有时候格式好一点，有时候更乱”，不可复现。

### D3 进度卡重、文案假、层级乱

- 卡片 + 边框 + 阴影 + 呼吸点，和聊天气泡争夺视觉层级。
- 初始文案硬编码，用户以为这是模型思考，实际是上传状态。
- 后果：等待时看不到真实进展，误以为卡死。

### D4 没有运行态遥测

- 没有 token、缓存命中、步数、工具数、上下文占比、耗时。
- 后果：用户不知道“在等什么、还要多久、花了多少”。

### D5 历史恢复只回放文本

- 服务端存 `reply` 文本；没有 blocks、usage、meta。
- 后果：恢复后表格再次变文本墙，且看不到本轮成本。

### D6 移动端长内容不可读

- 5/80 消息 >1200 字；表格宽、列多。
- 后果：正文横向溢出或挤压，阅读成本高。

---

## 3. 备选方案与评分

权重：正确性 40%、移动端体验 25%、成本 20%、风险 15%（风险 5=高，计分反向）。

| 方案 | C | UX | Cost | Risk | 加权 | 判断 |
|---|---:|---:|---:|---:|---:|---|
| A 继续加强正则清洗 | 1 | 2 | 5 | 3 | 2.35 | 拒绝：不产生结构 |
| B `rich-text` + HTML 转换 | 3 | 3 | 3 | 4 | 2.85 | 部分：表格布局/溢出/安全差 |
| **C 确定性 AST + 原生块渲染** | **4** | **5** | **3** | **2** | **4.05** | **采用** |
| D WebView/Markdown 组件 | 3 | 4 | 2 | 5 | 2.75 | 拒绝：包体/安全/一致性 |
| E 提示模型只输出纯文本 | 1 | 2 | 5 | 3 | 2.35 | 拒绝：脆弱且丢表格信息 |

选择 C：解析器只接受 Markdown 子集，不执行 HTML；表格用 `scroll-view` 横向滚动；列表/标题/代码块用原生 `view/text`。

---

## 4. 设计迭代记录（反驳 → 修正）

### R1 “cleanMarkdown 再加几条正则就行”

- 反证：8/80 表格，正则只能删 `|`，不能给出行列结构 **[M]**。
- 修正：AST 块级解析；cleanMarkdown 只保留为纯文本 fallback。

### R2 “用 rich-text 渲染 HTML 最快”

- 反证：小程序 `rich-text` 对 table 支持有限，宽表会溢出；HTML 注入风险；样式不可控 **[J][S]**。
- 修正：不生成 HTML；WXML 原生块 + `scroll-view`。

### R3 “让模型别输出 Markdown”

- 反证：提示词约束脆弱；表格是有效信息，禁掉会丢结构；历史数据仍是 Markdown **[J]**。
- 修正：渲染层兼容任意 Markdown 子集，不要求模型改口。

### R4 “表格直接横向滚动就行”

- 反证：45×28 表列宽不一，纯横向滚动会丢表头；移动端需要固定首列/表头 **[J]**。
- 修正：表格外层横向滚动 + 表头 sticky（小程序用首行重复/固定高度）；列宽按内容估算。

### R5 “把 reasoning_content 全量显示就是思考链”

- 反证：DeepSeek reasoning 可能很长；直接展示泄露推理细节、增加阅读负担；用户要的是进度不是 CoT **[J]**。
- 修正：默认只显示工具步骤/阶段；原始 reasoning 不回显，仅按要求回传 API。

### R6 “保留现在的卡片，换个颜色”

- 反证：用户明确说卡片生硬；卡片与气泡层级冲突 **[M]**。
- 修正：排版化 trace：左侧小图标 + 标题/元信息 + 可展开步骤；无边框阴影。

### R7 “呼吸灯继续用，简单”

- 反证：呼吸灯不表达状态；完成后还在动会误导 **[M]**。
- 修正：running 用旋转/脉冲图标，terminal 立即切静态 check/failed；CSS animation 只在 running class。

### R8 “token 按字符数估算”

- 反证：provider 已返回真实 usage（prompt/completion/cached） **[M]**；字符估算会偏差。
- 修正：优先 provider usage；字符估算只用于“没有 usage 的旧历史”，并标注估算。

### R9 “上下文百分比直接除 128k”

- 反证：仓库没有 context_window 证据；不同模型窗口不同 **[I]**。
- 修正：模型配置增加 `context_window`；没有配置时只显示 tokens，不显示百分比。

### R10 “history 里存 blocks，别存 markdown”

- 反证：blocks 是渲染缓存，解析器升级后旧 blocks 会僵化；Markdown 是源 **[J]**。
- 修正：服务端存 `reply_markdown` + usage/meta；前端每次解析；blocks 仅内存缓存。

### R11 “进度事件越多越好，每 token 都推”

- 反证：移动端轮询/渲染成本；事件过多会刷屏 **[J]**。
- 修正：只推阶段级事件（step/tool/result），每步最多 2 条；detail 限长。

### R12 “所有回答都展开表格”

- 反证：长表占屏；用户可能只想看结论 **[J]**。
- 修正：表格默认展示前 N 行 + “展开全部”；不截断数据，只控制可视高度。

### R13 “图标用 emoji 最省事”

- 反证：各机型 emoji 样式不一致，且无法做旋转/停止 **[J]**。
- 修正：CSS 图形/内联 SVG/现有 iconfont；running 动画，done 静态。

### R14 “先改 UI，token 以后再说”

- 反证：用户明确要 token/缓存/步数/上下文；usage 已经在 provider 返回，只是被丢弃 **[M]**。
- 修正：P1 先打通 usage 数据契约，再做 UI，避免二次改协议。

### R15 “表格按 header 列数直接全量渲染”

- 反证：45×28 = 1260 个单元格；小程序 `setData`/WXML 循环会明显变重，28 列在 320px 屏不可读 **[J][I]**。
- 修正：数据完整保留；默认只渲染前 8 行 + 横向滚动；超过 20 行折叠“展开全部”；列宽按内容估算；首列/表头 sticky 若小程序不支持则退化为普通横向滚动，不承诺未验证能力。

### R16 “每步 usage 相加就是总 token”

- 反证：每步 `prompt_tokens` 都包含 system+tools+history，直接相加会重复计费口径；上下文应取最后一次 prompt **[J]**。
- 修正：
  - `prompt_tokens_total = Σ 每步 prompt_tokens`（计费口径）
  - `completion_tokens_total = Σ 每步 completion_tokens`
  - `context_tokens = 最后一次 prompt_tokens`（上下文口径）
  - UI 分开显示“本轮 tokens”和“上下文 tokens”。

### R17 “cache 命中率按步平均”

- 反证：各步 prompt 长度不同，算术平均会失真 **[J]**。
- 修正：`cache_ratio = Σ cached_tokens / Σ prompt_tokens`；没有 `cached_tokens` 字段就不显示命中率，不把缺失当 0。

### R18 “历史只存正文，进度不用存”

- 反证：恢复后看不到本轮耗时/步数/工具；用户会再次觉得“不知道发生了什么” **[M]**。
- 修正：`AgentConversationMessage` 持久化 `reply_markdown`、`usage`、`run_meta`、有界的 `progress_events`（最多 40 条）；历史恢复默认收起。

### R19 “表格/列表用简单 split 就够”

- 反证：单元格里可能有转义 `\|`、对齐分隔 `:---:`、嵌套列表、代码块里的 `|` **[J]**。
- 修正：解析器状态机；代码围栏优先；表格分隔行必须匹配 `^\s*:?-{3,}:?\s*$`；支持 `\|` 转义；列表最多两层，超过则扁平化并保留缩进文本。

### R20 “表头 sticky 一定可用”

- 反证：小程序 `scroll-view` 内 `position: sticky` 兼容性未验证 **[I]**。
- 修正：先实现普通横向滚动；sticky 作为增强，真机验证失败就回退，不作为验收硬指标。

---

## 5. 最终架构

```
模型回复 Markdown
  → 后端：reply_markdown + usage + run_meta + progress_events（持久化）
  → 前端：Markdown AST 解析（纯函数）
      → Block Renderer（heading/paragraph/list/table/code/quote）
      → Inline Renderer（bold/code/link）
  → 运行态 Trace（排版化，非卡片）
      → 图标状态机 + 元信息（耗时/步数/工具/token/缓存/上下文）
  → 历史恢复：从 reply_markdown 重新解析 + usage/meta 回放
```

设计边界：

- 不改模型输出协议，不要求模型“别用表格”。
- 不接受 HTML 注入；解析器只处理白名单语法。
- 不伪造 token/上下文；拿不到就显示“未知”。

---

## 6. 数据契约

### 6.1 Usage

```json
{
  "prompt_tokens_total": 1234,
  "completion_tokens_total": 456,
  "total_tokens_total": 1690,
  "cached_tokens_total": 800,
  "cache_ratio": 0.648,
  "reasoning_tokens_total": null,
  "per_step": [{"step": 1, "prompt_tokens": 900, "completion_tokens": 200,
                "cached_tokens": 600}],
  "model": "deepseek-v4.1-flash-1017",
  "source": "provider|estimated"
}
```

- `prompt_tokens_total` 是**各步 prompt 之和**（计费口径），不是上下文；
- `context_tokens` 放在 RunMeta，取**最后一步** prompt；
- `cached_tokens_total` 来自 `prompt_tokens_details.cached_tokens` 的累计；
- `cache_ratio = cached_tokens_total / prompt_tokens_total`，分母为 0 或字段缺失 → null；
- 旧历史没有 usage → `source=estimated` 或 null，不冒充。

### 6.2 RunMeta

```json
{
  "turn": 3,
  "steps": 5,
  "tool_calls": 4,
  "elapsed_ms": 18240,
  "context_tokens": 9120,
  "context_window": null,
  "context_ratio": null
}
```

`context_window` 来自模型配置；没有就 null。

### 6.3 MdBlock

```json
{"type":"heading","level":2,"text":"一、用哪张表"}
{"type":"list","ordered":false,"items":["...","..."]}
{"type":"table","header":["填格位置","内容"],"rows":[["第4行","表号顺序号"]]}
{"type":"code","lang":"json","text":"..."}
```

### 6.4 TraceEvent

沿用现有 progress event；新增可选字段：

```json
{"stage":"step_2","status":"completed","title":"第 2 步：模型选择 1 个工具",
 "detail":{"tools":["template_get"]},"chain_kind":"tool"}
```

---

## 7. 解析算法（确定性）

支持子集：

1. 代码块 ```lang；围栏内不解析；
2. 标题 `#`~`######`；
3. 无序列表 `-/*/+`；有序 `1.`；最多两层，超出扁平化；
4. 表格：连续行含未转义 `|`，且第二行匹配 `^\s*:?-{3,}:?\s*$`；支持 `\|` 转义；
5. 引用 `>`；
6. 分隔线 `---`；
7. 段落：其余非空行聚合；
8. 行内：`**bold**`、`` `code` ``、`[text](url)`（链接只显示 text）。

不变量：

- 不输出 HTML；所有文本走 `text` 节点；
- 表格列数取 header 长度，缺列补空；
- 表格行数 >20 时 UI 折叠，但数据完整；
- 解析失败 → 原 Markdown 作为 paragraph fallback，不丢内容。

---

## 8. 渲染与移动端排版

### 8.1 块渲染

- heading：`h1 32rpx/700`、`h2 28rpx/700`、`h3 26rpx/600`（全部取现有字号阶梯）；
- body：28rpx，line-height 1.65，段间距 12rpx；
- list：项目符号/序号 + 缩进 20rpx；
- table：`scroll-view scroll-x`，单元格 24rpx，边框仅横线；sticky 为增强项，未验证则回退；
- code：等宽字体、浅灰底、横向滚动；
- quote：左侧细线 + 灰字。

### 8.2 表格

- 宽表横向滚动，列宽按内容估算；
- 默认渲染前 8 行，超过 20 行显示“展开全部”，数据不截断；
- 表头/首列 sticky 仅在真机验证通过后启用；失败则普通横向滚动；
- 45×28 表按 1260 单元格做性能基准，不假设 WXML 一定流畅；
- 单元格内 `<text>`，不嵌套复杂组件；
- 表格内 `\|` 转义为字面 `|`。

### 8.3 颜色/层级

- 正文 ink；元信息 muted；强调 brand；
- 不使用大面积卡片底色；
- 暗色模式用 CSS 变量，不写死颜色。

---

## 9. 运行态 Trace（替代卡片）

结构：

```
[图标] 正在查模板 · 第 2 步
       12.4s · 3 步 · 2 工具 · 3,240 tok · 缓存 1,024 (31%)
       ▸ 展开步骤
```

- 无卡片边框/阴影；左侧 2rpx 竖线或纯图标，融入正文。
- 图标状态：
  - running：旋转/脉冲（CSS animation）；
  - completed：静态 check；
  - failed：静态 warning；
  - waiting：静态 pause。
- 动画只在 `.running`；terminal 立即移除 animation class。
- 元信息只在有数据时显示；没有 usage 不显示 token。
- 展开后步骤行：图标 + 标题 + detail + 时间；默认收起。

---

## 10. 遥测

### 10.1 token / cache

- 目标契约：`model_gateway.chat_completion_message` 返回 `(message, config, usage)`；当前实现只返回 `(message, config)`，P1 补齐；
- runtime 按 step 记录 usage，聚合：
  - `prompt_tokens_total = Σ prompt_tokens`
  - `completion_tokens_total = Σ completion_tokens`
  - `cached_tokens_total = Σ cached_tokens`
  - `cache_ratio = cached_tokens_total / prompt_tokens_total`（分母 0 → null）
- `context_tokens` **不等于** `prompt_tokens_total`：前者取最后一步 prompt，后者是计费总和；
- 最终响应携带 `usage`；
- 不把 cache 命中率说成“省钱比例”（价格未知）。

### 10.2 上下文

- `context_tokens` 取最近一次 provider `prompt_tokens`（含 system+tools+history）；
- `context_window` 取模型配置；
- `context_ratio = context_tokens / context_window`；
- 没有 window → null，UI 只显示 tokens。

### 10.3 步数/工具/耗时

- `RunMeta.steps` = runtime step 数；
- `tool_calls` = 实际执行工具数；
- `elapsed_ms` = 端到端；
- 与 progress event 一致。

---

## 11. 生命周期

### 11.1 发送前

- 本地乐观消息：文本 + 本地图片；
- `saveCurrentSession()`；
- 运行态 trace 初始：图标 running，标题“准备中”。

### 11.2 上传中

- 每个附件上传事件；
- 完成后图片 URL 写入 `remoteImages`；
- 不把“正在上传”说成“模型思考”。

### 11.3 运行中

- runtime step/tool progress 事件；
- trace 更新标题/元信息；
- 图标 animation 保持 running；
- token 累计（step 完成时刷新）。

### 11.4 输出后

- 最终 Markdown 解析为 blocks；
- trace 切 completed，动画停止；
- usage/meta 展示；
- 历史持久化 `reply_markdown` + usage + meta + 有界 progress_events（≤40 条）。

### 11.5 失败/停止

- trace failed/cancelled，图标静态；
- 保留已产生步骤；
- 不冒充完成。

### 11.6 历史恢复

- 服务端 detail 返回 `messages[].reply_markdown/usage/meta`；
- 前端重新解析；
- 旧数据无 blocks/usage → 解析 Markdown，usage 不显示；
- trace 默认收起，显示历史耗时。

---

## 12. 验收指标

| 指标 | 目标 | 测法 |
|---|---|---|
| 表格渲染 | 20/20 fixture 无裸 `|` | 单测 + 页面截图 |
| 列表/标题 | 20/20 | fixture |
| 历史恢复表格 | 10/10 | 恢复后解析 |
| usage 字段 | provider 3 次一致 | 对照响应 |
| usage 口径 | 3 步合成：prompt_total≠context | 单测 |
| cache 加权 | 按 token 加权，非步平均 | 单测 |
| 45×28 表 | 1260 单元格可滚动、不崩溃 | 页面基准 |
| 转义管道 | `\|` 不拆列 | fixture |
| 历史 trace | 恢复后步数/耗时可见 | 历史用例 |
| 上下文 % | 仅当 window 已知；误差 ≤5% | 配置+provider |
| 首进度事件 | ≤1s | trace 时间 |
| 步骤更新 | ≤2s | 轮询 |
| 完成停动画 | terminal class 移除 | DOM/CSS 检查 |
| 320px 不溢出 | 表格横向滚动 | 截图 |
| 解析性能 | 10k 字 ≤50ms | 单测 |

---

## 13. 开发计划

### P0 基线与契约

- Markdown fixture 80 条（含 8 表格）；
- usage probe 固化；
- 后端返回 `usage` + `run_meta`；
- 验收：数据可读、字段齐全。

### P1 解析器

- `markdown-blocks.ts`；
- 表格/列表/标题/代码；
- 单测 20 表格 + 20 列表；
- 验收：无裸 `|`，fallback 不丢内容。

### P2 渲染

- `md-view` WXML/组件；
- 表格 scroll-x/sticky；
- 历史恢复接入；
- 验收：页面 fixture + 历史 10 条。

### P3 Trace

- 排版化 trace，替换卡片；
- 图标状态机；
- token/cache/steps/context 元信息；
- 验收：running 动画、terminal 停止、320px。

### P4 集成与回归

- 页面 14/14；
- 80 条历史重放；
- P95 解析/渲染；
- 验收：无 JS error，无裸 Markdown。

---

## 14. 风险与 INCONCLUSIVE

- 上下文窗口无配置 → 百分比无法证明，先只显示 tokens。
- 表格 sticky 在小程序 `scroll-view` 的实现受限，需实测。
- 极长表格性能未测。
- reasoning_content 不展示；如果用户要求逐字思考，需要另设开关与脱敏。
- 旧历史没有 usage，只能显示“未知”。
- 图标资源/暗色模式未验证。

---

## 16. 设计自检修正

| 初稿 | 反证 | 修正 |
|---|---|---|
| C 加权 3.85、B/D 3.05 | 按权重重算：C 4.05、B 2.85、D 2.75 | 已改表 |
| “进度卡有呼吸点” | 进度卡 CSS 无 animation；呼吸点来自 typing dots `.dot` | 已改 §1.3 |
| “45×28 表” | 用户样例给出；数据库只验证“含表格”，未逐表验尺寸 | 保留为用户样例，不当作全量统计 |
| “usage 已在 provider 返回” | 直接请求实测 usage 字段；但当前网关丢弃 | 设计为 P1 打通，不假设现在已有 |
| “reasoning_content 必须回传” | 本地 DeepSeek 文档明确；当前 runtime 已改为保留 | 已作为约束，不作为 UI 展示 |

---

## 15. 设计完成判定

- [x] 量化格式问题（8/80 表格、14/80 列表）
- [x] 源码级根因（cleanMarkdown、`<text>`、路径绕过、卡片）
- [x] 5 个方案评分与取舍（修正后 C=4.05）
- [x] R1–R20 反驳与修正
- [x] 数据契约（Usage/RunMeta/MdBlock）
- [x] 解析/渲染/Trace/生命周期
- [x] 验收指标与 P0–P4
- [x] INCONCLUSIVE 清单
- [ ] 开发与页面验证（下一阶段）
