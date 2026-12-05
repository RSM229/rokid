# 多实例 P3：Alertmanager webhook 端到端（2026-12-06）

## 1. 链路

```
Prometheus -> Alertmanager -> rokid-alert-sink (webhook)
          -> /app/var/logs/alerts.log
          -> Promtail -> Loki
```

新增 `monitoring/alert_sink.py`：

- `POST /alert` 接收 Alertmanager webhook JSON；
- 追加写入共享 `/app/var/logs/alerts.log`；
- 无第三方依赖。

Promtail `__path__` 从 `app-*.log` 扩到 `*.log`，覆盖 `alerts.log`。

## 2. 实测

人工投递告警：

```
POST :9093/api/v2/alerts -> 200
```

sink 收到：

```
{"kind":"alertmanager","payload":{"receiver":"webhook","status":"firing",
 "alerts":[{"labels":{"alertname":"TestAlert","severity":"warning"}}...]}}
```

Loki 查询：

```
{job="gdjl-backend"} |= "TestAlert"
-> 1 stream，返回完整 Alertmanager payload
```

说明 Prometheus/Alertmanager/webhook/日志/Loki 链路可用。

## 3. 限制

- **不是人工通知**：没有邮件/IM/短信/webhook 外部通道；
- sink 只是本机审计日志；
- Alertmanager API `DELETE /api/v2/alerts` 不支持（405），测试告警只能等 `endsAt` 过期；
- 未做真实 Prometheus 规则触发 -> 通知演练，只做了 API 投递；
- 无静默/抑制规则；
- 未配置告警分级路由。

## 4. 仍未完成

- 真实通知通道（企业微信/钉钉/邮件）；
- Alertmanager 告警演练（规则触发）；
- Grafana 展示 Alertmanager；
- 全量测试 27 failures/83 errors；
- 前端 progress HTTP 合并；
- 长上下文并发压测。
