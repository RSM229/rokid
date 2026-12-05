# 多实例 P3 补充：exporters 与滚动脚本（2026-12-06）

## 1. exporters

新增：

- node_exporter v1.8.2：`127.0.0.1:9100`
- nginx-prometheus-exporter 1.3.0：`127.0.0.1:9113`
- mysqld_exporter 0.16.0：`127.0.0.1:9104`

nginx 增加受控 `stub_status`：

```nginx
location = /nginx_status {
    stub_status;
    allow 127.0.0.1;
    allow 172.16.0.0/12;
    deny all;
}
```

Prometheus targets 实测全部 up：

```
backend-1:8000/metrics up
backend-2:8000/metrics up
backend-3:8000/metrics up
mysqld-exporter:9104/metrics up
nginx-exporter:9113/metrics up
node-exporter:9100/metrics up
```

### MySQL exporter 踩坑

v0.16 使用 `DATA_SOURCE_NAME` 时报：

```
failed to validate config ... no user specified
```

改为：

```yaml
command: ["--mysqld.username=root", "--mysqld.address=mysql:3306"]
environment:
  MYSQLD_EXPORTER_PASSWORD: "Admin123"
```

后启动并 target up。

注意：使用 root 连接 MySQL exporter，内部网络；应改为专用只读 exporter 账户（未做）。

## 2. Loki 就绪

此前 `/ready` 503；当前重启后：

```
LOKI_READY=200
ready
```

说明之前是启动期未就绪，不是持续故障；修正此前 INCONCLUSIVE 记录。

## 3. 滚动脚本

新增 `scripts/rollout_backend.sh`：

- 逐个 `docker restart` backend-1/2/3；
- 轮询 Docker healthcheck；
- unhealthy/missing/timeout 立即退出，不再动剩余副本。

语法校验：

```
bash -n scripts/rollout_backend.sh -> SYNTAX_OK
```

**未执行真实滚动演练**；nginx 仍是静态 upstream + 被动 `max_fails`，没有主动摘流。

## 4. 仍未完成

- Alertmanager/通知未部署；
- Grafana 无正式 dashboard；
- mysqld_exporter 用 root，需专用账户；
- 无 Prometheus retention/容量评估；
- 滚动脚本未演练，nginx 无主动 health 摘除；
- 全量测试仍有 27 failures/95 errors（环境/SQLite 差异）；
- `append_progress_event` 未批量化；
- 前端未真机测 setData 收益。
