# 多实例 P4：全局模型并发实测与 Grafana Dashboard（2026-12-06）

## 1. 全局模型并发实测

环境：3 backend 副本，nginx 入口，官方 DS `deepseek-v4.1-flash-1017`，8 个并发 `/api/agent/runtime/chat`（短请求），采样 Redis：

```
gdjl:model:slots:bailian:deepseek-v4.1-flash-1017
```

结果：

```
RESULTS 8 × 200
耗时 0.90–2.37s
PEAK_SLOTS 4
```

结论：

- 3 副本下全局并发没有超过 4；
- Redis semaphore 在跨副本生效；
- 8 个请求全部成功，没有排队超时；
- 这只是短请求，不代表长 Agent/工具链的 p95。

## 2. Grafana Dashboard

新增 provisioning：

- `monitoring/grafana/provisioning/dashboards/dashboard.yml`
- `gdjl.json`，UID `gdjl-overview`

面板：

- HTTP RPS；
- HTTP p95；
- Model slots in use；
- Scheduler leader；
- DB pool checked out；
- Targets up；
- MySQL connections；
- MySQL buffer pool reads/s；
- Nginx active connections；
- Node load1；
- Node available memory GiB。

验证：

```
GET /api/search?query=GDJL
-> folder GDJL + dashboard gdjl-overview

GET /api/dashboards/uid/gdjl-overview -> 200
```

Prometheus datasource UID 固定为 `prometheus`，Loki 数据源存在。

## 3. 仍未完成

- Alertmanager 与通知未部署；告警只在 Prometheus。
- Dashboard 面板表达式尚未逐一验证数据渲染（只验证 provisioning）。
- 8 并发是短请求；未压测长工具链/长上下文。
- 全局模型队列等待指标未在本次压测中量化 p95。
- node/nginx/mysql exporters 已 up，但 dashboard 未纳入 MySQL/节点面板。
- 滚动脚本仍未真实演练。
- 全量测试 27 failures/95 errors 未清零。

## 4. 提交

见本轮 commit。
