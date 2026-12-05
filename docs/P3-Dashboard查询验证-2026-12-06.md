# P3 验证：Grafana Dashboard 查询有数据（2026-12-06）

逐个执行 dashboard 里的 Prometheus 表达式：

| 面板 | 查询 | 结果 |
|---|---|---|
| HTTP RPS | `sum(rate(gdjl_http_requests_total[1m]))` | 3.13 |
| HTTP p95 | `histogram_quantile(0.95, ...)` | 22.6 ms |
| Model slots | `max(gdjl_model_slots_in_use)` | 1 |
| Scheduler leader | `max(gdjl_scheduler_leader)` | 1 |
| DB pool | `max(gdjl_db_pool_checked_out)` | 0 |
| MySQL connections | `mysql_global_status_threads_connected` | 18 |
| Nginx active | `nginx_connections_active` | 1 |
| Node load1 | `node_load1` | 4.57 |
| Node available | `node_memory_MemAvailable_bytes / ...` | 232.5 GiB |

结论：dashboard 不是“空面板”，表达式均能取到数据。

限制：

- 只是瞬时值，不是面板渲染截图；
- Grafana UI 未做视觉回归；
- `http_rps` 低是因为采样时无压测流量；
- 没有验证 panel 单位/阈值配置。

## 测试 runner

模块级隔离 runner 对部分 pytest 模块返回 `rc=5`（未收集），不能作为全量通过率；已停止。全量 discover 仍为：

```
771 tests / 44 failures / 29 errors
```

## 提交

见本轮 commit。
