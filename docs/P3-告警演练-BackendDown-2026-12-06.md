# P3 告警演练：GdjlBackendDown 真实触发（2026-12-06）

## 1. 步骤

1. 从 nginx upstream 临时移除 `rokid_glass-backend-3` 并 reload；
2. `docker stop rokid_glass-backend-3`；
3. 等待 100s；
4. Prometheus 规则 `GdjlBackendDown`（for 1m）触发；
5. Alertmanager webhook 写入 `/app/var/logs/alerts.log`；
6. 恢复容器、重新加入 upstream、reload；
7. 验证 target up、告警清除。

## 2. 证据

Prometheus：

```
GdjlBackendDown critical instance=rokid_glass-backend-3:8000
```

Alertmanager sink：

```json
{"kind":"alertmanager","payload":{
  "receiver":"webhook","status":"firing",
  "alerts":[{"labels":{"alertname":"GdjlBackendDown",
  "instance":"rokid_glass-backend-3:8000","job":"gdjl-backend","severity":"critical"}}]}}
```

恢复后：

```
http://rokid_glass-backend-3:8000/metrics up
Prometheus alerts -> 空
HEALTH=200
```

## 3. 结论

- 不是只用 API 伪造告警；真实 `up==0` 触发规则；
- Alertmanager → sink → 日志链路收到；
- 恢复后 target 与告警都恢复；
- 临时摘流避免用户流量打到停止副本，期间 health 200。

## 4. 限制

- 没有真正通知到人（sink 只是本地日志）；
- 没有测 Alertmanager 去重/抑制/静默；
- 只有单个 target down，未测多实例同时故障；
- 没有请求级错误率采样；
- 演练窗口约 2 分钟，生产容量降为 2 副本。
