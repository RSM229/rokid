# P1：scheduler leader 故障接管演练（2026-12-06）

## 1. 背景

`main.py` 使用 Redis `SET gdjl:scheduler:leader <token> NX PX 30000` + 5s 续租；leader 丢失后其他副本应接管。

## 2. 演练

- 根据最新 leader 日志推测 backend-1 为当前 leader；
- `docker restart rokid_glass-backend-1`；
- 等 45s；
- 检查 Redis 租约与各副本日志。

结果：

```
Redis TTL = 27
Redis token = 587919700e334ae5a1cf2ad06900fbc0（已变化）

backend-1: 本 worker 不是 leader
backend-2: 2026-12-06 05:56:23 本实例成为 leader，启动后台任务
backend-3: 无 leader 日志
HEALTH=200
```

## 3. 结论

- 旧 leader 重启后，另一个副本在租约过期后接管；
- 不是所有副本同时启动调度；
- 服务 health 200；
- 周期文书/日记/质量守护在 backend-2 启动。

## 4. 限制

- 无法从日志唯一确认重启前 leader，只能按最新日志推测；
- 没有验证接管瞬间是否重复执行定时任务；
- 没有测 leader 容器长时间宕机/网络分区；
- 没有请求级业务验证；
- 只演练一次。
