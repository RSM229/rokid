# 多实例 P3：Alertmanager 接入（2026-12-06）

## 1. 部署

新增 Alertmanager 0.27.0：

- `127.0.0.1:9093`
- 配置 `monitoring/alertmanager.yml`
- 数据卷 `alertmanager_data`

Prometheus：

```yaml
alerting:
  alertmanagers:
    - static_configs:
        - targets:
            - rokid-alertmanager:9093
```

## 2. 实测

```
GET /api/v1/alertmanagers
-> activeAlertmanagers:
   http://rokid-alertmanager:9093/api/v2/alerts
   droppedAlertmanagers: []

GET :9093/-/ready -> 200
```

## 3. 关键限制

Alertmanager receiver 是：

```yaml
receivers:
  - name: noop
```

**没有配置任何通知通道**：

- 告警会进入 Alertmanager；
- 不会发邮件/IM/webhook；
- 不能宣称“告警会通知到人”。

需要下一轮接入真实 webhook/邮件/企业微信/钉钉。

## 4. 测试夹具实验失败

尝试在 `tests/__init__.py` 全局建 SQLite schema 以消除全量测试 `no such table`：

- 导入 `app.models`：无模型注册，失败；
- 导入 `app.main`：全量仍 27 failures / 83 errors；
- 说明测试各自建独立 SQLite/依赖模块级初始化，全局建表无效。

已回退该实验，不保留误导性“修复”。

## 5. 仍未完成

- Alertmanager 无真实 receiver；
- 全量测试 27 failures/83 errors；
- Grafana 未展示 Alertmanager 告警状态；
- 无静默/抑制规则；
- 无告警演练（人为触发 -> 接收到通知）。
