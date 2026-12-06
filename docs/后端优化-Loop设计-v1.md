# 后端优化 Loop 设计 v1（2026-12-06）

> 目标：优化后端 Agent 主链路/API/DB/Redis/模型/事件写入，收益落到真实请求的延迟、成功率、稳定性。  
> 不做纯基础设施表演；前端、nginx、MySQL、Redis、监控全部参与验收。

---

## 0. 范围与非目标

### 范围

- Agent runtime：模型排队、超时/重试、上下文、工具链、事件写入、progress。
- API：响应体、分页、序列化、错误路径、超时。
- MySQL：查询计划、索引、N+1、事件写入、连接池。
- Redis：seq/turn、模型信号量、租约、缓存、限流。
- nginx/中间件：upstream、超时、重试、故障切换、keepalive。
- 监控：Prometheus/Loki/Grafana/告警。
- 前端消费端：只验证请求 payload、超时、错误处理，不做前端重构。

### 非目标

- 不再做前端 FPS/storage/P4/P6 专项（已收口/暂缓）。
- 不做无 SLO 的大规模基础设施重写。
- 不为“看起来优化”改架构。
- 不把单机/短请求结论外推到长上下文/工具链。

---

## 1. 当前基线

### 部署

- FastAPI async，3 backend 副本 ×2 uvicorn workers；
- nginx upstream `backend_pool` + keepalive；
- MySQL 8.0.46、Redis 7、Prometheus/Grafana/Loki；
- 6 worker 进程 ×（5+10）连接 = 90 < MySQL 151。

### 已有测量

| 项 | 数据 |
|---|---|
| 读接口 1/2/3 副本 | 106 / 154–159 / 166 rps，p95 90–110ms |
| Agent 16 并发短请求 | 16/16 200，peak slots 16，0.92–1.62s |
| 官方 DS 32 并发短请求 | 38.27 rps，p95 760ms |
| 官方 DS thinking 32 并发 | 12.82 rps，p95 2.399s |
| 30.5k 字输入 8 并发 | 4.68 rps，p95 1.14s |
| 历史分页 46 条 | 30+16，字节 -41.1%，p50 -12.7% |
| nginx 停 1 副本 | p95 5.06s→2.057s |
| Redis PING | ~2.4ms |

### 已知风险

- Agent 延迟受模型/工具链主导，读接口优化不等于 Agent 优化；
- progress 事件每事件 commit 仍有写放大；
- 会话列表/详情存在 count/first-user 额外查询；
- 3 副本故障切换仍有 2s 窗口；
- 长上下文/65k 输出未测；
- nginx 动态 resolve 换 IP 有过渡错误。

---

## 2. 性能模型

### Agent 请求

```
总延迟 ≈ 模型排队 + 模型生成 + 工具执行 + DB 写 + 序列化 + nginx
```

尾部延迟来源：

- provider 限流/抖动；
- 模型信号量排队；
- 工具串行/重复调用；
- 事件 per-event commit；
- 大 payload 序列化。

### 读 API

```
延迟 ≈ DB 查询 + ORM 序列化 + nginx + 网络
```

### 事件写入

```
写放大 ≈ 事件数 × commit + seq/turn 更新
```

### 副本

副本只提升读/并发承载，不提升模型容量；模型容量按 provider profile 计。

---

## 3. 三层 Loop

### 3.1 设计 Loop（D-loop）

```
Frame（用户可见后端问题/SLO）
→ Baseline（真实请求/DB/Redis/模型）
→ Hypothesis（可证伪）
→ Alternatives（至少 3 个）
→ Rebuttal（会不会转移瓶颈/破坏语义）
→ ADR（做/不做/延后）
```

退出条件：有基线、有对照、有回退；无法证明标 INCONCLUSIVE。

### 3.2 开发 Loop（I-loop）

```
单变量改动
→ 单测/集成测试
→ 微基准
→ 真实接口基准
→ 对比 p50/p95/错误/DB/Redis
→ Keep or Revert
→ Commit + evidence
```

规则：一次只改一个变量；没有测量不合并；回归立即回退。

### 3.3 系统 Loop（S-loop）

每 2–3 个改动做：

- 1/2/3 副本；
- 混合读 + Agent；
- 工具链/长上下文；
- 故障注入（停副本/Redis/DB 只读）；
- Prometheus/Grafana/Loki 对照。

只有 S-loop 通过，才允许写“优化完成”。

---

## 4. 工作流

### A. Agent runtime / 模型

- 模型信号量与排队；
- 超时/重试/幂等；
- 上下文压缩；
- 工具串行/并行/重复调用；
- 流式/进度事件。

### B. API / 序列化

- 响应 payload；
- 分页/字段裁剪；
- 错误路径；
- gzip/keepalive；
- 超时与取消。

### C. MySQL

- 查询计划/索引；
- N+1；
- 会话列表/详情 count；
- 事件写入批处理；
- 连接池。

### D. Redis

- seq/turn；
- 模型信号量；
- 调度租约；
- 缓存/防击穿；
- 限流。

### E. nginx / 中间件

- upstream/超时/重试；
- 故障切换；
- keepalive；
- 限流/熔断。

### F. 可观测性

- 指标/日志/追踪；
- SLO 告警；
- 慢查询/慢请求。

---

## 5. 指标与 SLO

| 层 | 指标 | 目标 |
|---|---|---|
| Agent | p95 延迟 | 有基线后定 |
| Agent | 错误率 | <1% |
| Agent | 模型排队 p95 | ≤1s |
| API | 读 p95 | ≤100ms |
| DB | 查询 p95 | 有基线后定 |
| DB | 连接使用 | <80% |
| Redis | P99 | <5ms |
| nginx | 5xx | <0.5% |
| 故障切换 | 停 1 副本错误 | 0 |

---

## 6. 假设与反驳

### H1：Agent 延迟主要是模型，不是 DB

反驳：如果 DB/事件写入占大头，优化模型无效。  
验证：分解 request trace（模型/工具/DB/序列化）。

### H2：progress 事件 per-event commit 是写放大

反驳：共享事务实验曾无显著收益。  
验证：12 事件独立 commit vs batch，测 DB commit 次数/p95。

### H3：会话列表 count/first-user 额外查询可合并

反驳：46 条会话太小，收益可能低。  
验证：EXPLAIN + 查询次数 + p95，大/小会话对照。

### H4：模型信号量 32 过高导致排队尾部

反驳：32 并发实测 0 错误；长输出未测。  
验证：thinking/长输出 16/32 对照。

### H5：工具串行是 Agent 主延迟

反驳：工具可能本来就依赖前序结果。  
验证：trace 分解 + 并行候选；不破坏语义才做。

### H6：3 副本已经足够

反驳：副本不提升模型容量。  
验证：固定模型并发下 2/3 副本 Agent 压测。

### H7：Redis 是瓶颈

反驳：PING 2.4ms，无 eviction。  
验证：Redis 命令耗时/热点 key；无证据不调。

### H8：MySQL buffer pool 需要调大

反驳：命中率 99.9999%，当前不是瓶颈。  
验证：调 1GB 对照；无收益回退。

### H9：nginx keepalive 已足够

反驳：故障切换仍 2s。  
验证：停副本/换 IP 对照；主动健康检查另评估。

### H10：前端 payload 是后端问题

反驳：前端已做分页/增量；后端只保证字段稳定。  
验证：真实请求 payload/序列化；不做前端重构。

---

## 7. 每轮交付

- 一个工作流、一个变量；
- 基线 → 改动 → 测试 → 基准 → 结论；
- 代码/配置/文档；
- 前端消费端/nignx/DB/Redis/监控至少一项对照；
- 失败/无收益写 INCONCLUSIVE，并回退。

---

## 8. 前三轮

### Round 1：基线

- Agent trace 分解：模型/工具/DB/序列化；
- 读 API 查询次数/EXPLAIN；
- progress 事件 commit 次数；
- Redis 命令耗时；
- 前端真实 payload/超时；
- 输出 baseline 表。

### Round 2：DB/事件写入

- 选一个最高收益点；
- 索引/查询合并/批量写；
- 对照 p95/查询次数/DB 连接。

### Round 3：Agent runtime

- 模型排队/超时/工具链；
- 16/32 并发 + 长输出；
- 对照错误率/p95。

---

## 9. 约束

- 不重复前端性能专项的漂移；
- 每个优化必须回答“用户请求哪里变快/更稳”；
- 不做无证据的基础设施重写；
- 生产改动必须有回滚；
- 前端/中间件只做消费端验证，不扩大范围。
