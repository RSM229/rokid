# 前端彻底优化 + 全链路性能 Loop 设计 v2

> 目标不是“再改几个 setData”，而是把前端数据层/渲染层重构，同时用后端、中间件、监控数据闭环验证。  
> 原则：一次只改一个变量；没有基线不改；没有测量不算完成；回归立即回退。

---

## 0. 范围与非目标

### 范围

- 小程序 Agent 页面：消息数据、历史恢复、Markdown 渲染、progress、storage、WXML 节点。
- 后端：Agent runtime、模型 profile/并发、事件写入、progress、DB 查询。
- 中间件：nginx、Redis、MySQL、Prometheus/Grafana/Loki。
- 验证：真机/模拟器指标、微基准、集成压测、故障注入、滚动发布。

### 非目标

- 不重写业务功能；
- 不为了“看起来快”删功能；
- 不把未测量的优化说成收益；
- 不在没有回滚方案时改生产关键路径。

---

## 1. 已有证据（基线）

### 前端静态事实

```
pages/agent/index.ts   364,728 bytes
pages/agent/index.wxml  60,918 bytes
pages/agent/index.wxss 140,468 bytes
setData(...) 调用点     249
wx:for                  36
CSS 规则                585
rich-text               0
```

### 前端结构性问题

1. `applyConversationDetail` 全量 `messages` setData，无分页/虚拟列表。
2. WXML 每条 assistant：`blocks → segments → table cells` 嵌套渲染，节点数随长回答增长。
3. `saveCurrentSession` 把完整 `messages`（含 blocks/segments/progress/cards）写入 `wx.setStorageSync`，并保留 30 条历史。
4. 249 个 setData 中仍有大量 `setData({messages})` 全量写。
5. progress 仍是 1.2s 轮询 + 1s 计时器。
6. 没有真机 setData 字节/耗时/首屏/FPS/storage 数据。

### 后端/中间件基线

- 3 副本读接口：166 rps / p95 90ms；2 副本 154–159 / 89–99ms；1 副本 106 / 110ms。
- 官方 DS 并发实测：32 并发 38.27 rps、p95 760ms、0 错误；Qwen 16 并发 11.41 rps。
- 本地 DS 4 并发，不用于生产。
- Redis seq p50 0.96ms；progress HTTP batch 5.6–6×。
- MySQL buffer pool 128MB，命中率 99.999921%，当前不是读路径瓶颈；6 workers × 15=90 连接 < 151。
- Prometheus 目标全 up，Grafana 11 面板，Loki 可查，7 条告警规则。

---

## 2. 性能模型（用于判断改哪里）

### 前端 setData

全量写：

```
payload ≈ Σ(message.text + segments + blocks + cards + progress)
主线程成本 ≈ 序列化(payload) + 视图 diff + 节点更新
```

单条路径：

```
payload ≈ 1 条消息
主线程成本 ≈ 序列化(1 条) + 该消息节点 diff
```

### 历史 storage

```
每次保存 ≈ 30 × 单会话完整消息 JSON
```

同步 `wx.setStorageSync` 会阻塞 JS 主线程；消息里的 blocks/segments 让体积成倍放大。

### WXML 节点

```
节点数 ≈ Σ_messages (blocks × segments + table cells + cards + progress)
```

历史全量渲染时，节点数随会话长度线性增长；长回答会放大常数。

### progress 请求

```
QPS ≈ 活跃会话数 / 轮询间隔
```

1.2s 轮询在无变化时仍发请求；批量只减少单轮请求数，不消除空轮询。

---

## 3. 两层 Loop

### 3.1 设计 Loop（D-loop）

每一步都必须有证据和反驳：

```
Frame（用户可见问题/SLO）
  ↓
Instrument（基线：真机/压测/日志）
  ↓
Hypothesis（可证伪）
  ↓
Alternatives（至少 3 个方案，成本/风险/收益）
  ↓
Rebuttal（反例：会不会转移瓶颈/破坏语义）
  ↓
Decision（ADR：做/不做/延后）
  ↓
Repeat
```

退出条件：

- 方案有基线、有对照、有回退；
- 反例已被回答；
- 不确认的参数标 INCONCLUSIVE。

### 3.2 开发 Loop（I-loop）

```
One change
  ↓
静态检查/单测
  ↓
微基准（单点）
  ↓
集成基准（真实页面/真实 API）
  ↓
对比基线（p50/p95/字节/节点/错误）
  ↓
Keep or Revert
  ↓
Commit + evidence
```

规则：

- 一次只改一个变量；
- 没有测量不合并；
- 回归立即 revert；
- 每次记录“假设-结果-反驳”。

### 3.3 系统 Loop（S-loop）

每完成 2–3 个前端/后端改动，做一次全链路：

- 1/2/3 副本；
- 混合读 + Agent 请求；
- 长上下文/工具链；
- 滚动/故障注入；
- 看 Prometheus/Loki/Grafana。

只有 S-loop 通过，才允许把“优化完成”写进结论。

---

## 4. 指标与 SLO

### 前端（必须真机/模拟器）

| 指标 | 目标 |
|---|---|
| progress 单次 setData 字节 | 只含 1 条消息 |
| 历史首屏渲染 | 只渲染最近 20–30 条 |
| storage 单次写入 | 只写摘要，< 100KB |
| storage 写入耗时 | 不阻塞 >16ms |
| 滚动 FPS | ≥55（目标 60） |
| 历史打开 | 有基线后定目标 |
| 页面内存 | 不超过基线 +10% |

### 后端

- 读接口 p95 ≤100ms（当前 90ms）；
- Agent 错误率 <1%；
- 模型队列等待 p95 ≤1s；
- 事件写入 p95 保持 ≤2ms；
- 无 seq/turn 冲突。

### 中间件

- nginx 5xx <0.5%；
- Redis P99 <5ms；
- MySQL 连接 <80%；
- Prometheus 目标全 up；
- 滚动期间 health 探测 0 5xx。

---

## 5. 假设与反驳

### H1：storage 同步写完整消息是主线程大头

反驳：

- 如果保存只在 onHide 发生，用户感知可能低；
- 但上传/切换/发送多点调用，仍可能卡。

验证：真机 storage 写入耗时 + payload 字节；A/B 只改 storage。

### H2：历史全量渲染导致长会话卡顿

反驳：

- 如果用户历史很短，收益低；
- 虚拟列表可能增加滚动抖动。

验证：构造 30/100 条消息，测首屏/滚动。

### H3：Markdown 块节点是渲染大头

反驳：

- 解析已缓存；慢可能在 setData 序列化，不是解析。

验证：分离 parse 时间 vs setData 时间 vs 渲染节点数。

### H4：全量 setData 是主要开销

反驳：

- 单条路径已用于 progress；其他操作低频，收益可能小。

验证：统计每类 setData 次数与 payload，按频率排序。

### H5：轮询是网络/电量问题

反驳：

- 后端 progress 写入仍每事件 commit；减少请求可能减少事件持久化机会。

验证：空轮询比例、请求耗时、事件丢失风险。

### H6：分包/拆组件能改善首屏

反驳：

- 页面是主包核心页，拆分包可能增加跳转成本。

验证：包体分析 + 首屏时间；没有数据不做。

### H7：后端模型并发已足够

反驳：

- 官方 API 32 并发只是短请求；thinking/长输出/工具链未测。

验证：官方 32 并发长输出；Qwen 16；本地 4。

### H8：MySQL 需要调 buffer pool

反驳：

- 命中率 99.9999%，不是当前瓶颈。

验证：调 1GB 对照；若无收益回退。

### H9：3 副本提升 Agent 吞吐

反驳：

- 模型是共享资源；副本只增加并发，不增加模型容量。

验证：固定模型 semaphore 下 2/3 副本 Agent 压测。

### H10：progress batch 已经足够

反驳：

- 只省 HTTP，不省 DB commit；82ms 仍主要来自 12 次 commit。

验证：共享事务实验；已证明无显著收益，回退。

---

## 6. 开发阶段

### P0：测量与基线（不改 UI）

- 前端 debug 指标：setData 字节/耗时、storage 字节/耗时、首屏、FPS；
- 后端：读/Agent/模型队列/DB；
- 中间件：nginx/Redis/MySQL/Prometheus；
- 产出 baseline 表。

**没有 P0 数据，不做 P1。**

### P1：storage 瘦身

- RawMessage / RenderMessage 分离；
- storage 只存会话摘要（conversationId/title/updatedAt/lastPreview）；
- `wx.setStorageSync` → `wx.setStorage` + debounce；
- 历史从服务端恢复，本地只做索引；
- 验收：storage payload 降低、写入不阻塞。

### P2：增量 setData

- 建立 `patchMessage(index, patch)`；
- 把高频 `setData({messages})` 改成单条路径/多路径批量；
- 先做 progress、展开/收起、上传状态、表单字段；
- 验收：每次更新 payload 只含变化字段。

### P3：历史分页/虚拟列表

- 默认渲染最近 20–30 条；
- “加载更早”分页；
- 视口外消息不渲染/折叠；
- 验收：30/100 条历史的节点数和首屏时间。

### P4：Markdown 渲染收敛

- 消息气泡组件化；
- blocks/segments 预计算缓存；
- 长表格默认折叠，按需展开；
- 验收：节点数/渲染时间下降，不改变显示。

### P5：progress 推送/退避

- 评估 SSE/WebSocket；
- 至少自适应轮询：有事件 1.2s，空闲退避；
- 验收：空轮询请求下降，不丢 terminal。

### P6：分包/页面拆分

- 按组件拆 WXML/WXSS；
- 非首屏模块分包；
- 验收：首屏包体/解析时间。

### P7：全链路 S-loop

- 1/2/3 副本；
- 混合读 + Agent；
- 长上下文/工具链；
- 滚动/故障注入；
- 更新验收审计。

---

## 7. 跨层约束

前端优化不能只看页面：

- 减少 progress 请求 → 后端 progress 事件写入次数也要核对；
- storage 只存摘要 → 历史恢复必须依赖服务端，断网行为要定义；
- 增量 setData → 后端回执字段必须稳定，不能靠前端拼；
- 历史分页 → 后端 detail API 需要分页参数；
- 分包 → 不能影响 Agent 主流程。

后端/中间件优化不能只看吞吐：

- 模型并发提高会压 provider；
- 副本增加会增加 DB 连接；
- Redis 单点故障会降级模型限流；
- 告警/日志必须能定位新瓶颈。

---

## 8. 回退与证据

每个阶段必须记录：

```
基线 -> 改动 -> 测量 -> 反驳 -> 结论
```

不达标：

- 回退代码；
- 保留实验记录；
- 标 INCONCLUSIVE，不硬说成功。

---

## 9. 第一轮（下一轮执行）

1. 只做 P0：
   - 真机/模拟器前端指标采集方案；
   - 统计 249 个 setData 的 payload/频率；
   - storage 实际字节；
   - 历史 30/100 条渲染基线；
   - 后端/中间件基线复核。
2. 输出 baseline 表 + 第一版 ADR。
3. 不在 P0 前改业务代码。

---

## 10. 结论

当前前端优化只是两处局部改动，不是极致。

彻底优化需要：

- 数据层重构（raw/render 分离、storage 瘦身）；
- 渲染层重构（分页/虚拟列表/组件化）；
- 更新模型重构（全量 setData → 增量）；
- 网络模型优化（轮询→推送/退避）；
- 后端/中间件的对照压测与故障验证。

这份文档是 Design Loop 的入口；开发 Loop 从 P0 基线开始，逐项验证。
