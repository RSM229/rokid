# 架构改造 Slice 12：report_scopes 下沉，破 daily/period 环（2026-12-06）

## 1. 目标

破：

```
daily_diary_service -> period_report_service
period_report_service -> daily_diary_service
```

`period_report_service` 只反向依赖 `daily_diary_service.SCOPE_LOG`。

## 2. 改动

新建 `app/services/report_scopes.py`：

```python
SCOPE_LOG = "log"
```

- `daily_diary_service` 改为 import `SCOPE_LOG`；
- `period_report_service` 改为 import `SCOPE_LOG`；
- 不再 `from app.services.daily_diary_service import SCOPE_LOG`。

## 3. 验证

```
tests/test_period_report_service.py: 1 passed
tests/test_daily_diary_auto.py
tests/test_period_batch_greenlet.py
12 passed
health 200
```

合计 13 passed。

## 4. 依赖门禁

```
service_to_router=0
cycles=2   # 3 → 2
```

剩余环：

```
54：app.db + models（基础层）
2：form_renderer/municipal_fillers
```

## 5. 风险

- SCOPE_LOG 是字符串常量，行为不变；
- daily_diary_service 仍依赖 period_report_service（单向）；
- 2 个测试文件不在容器旧快照里，已临时同步。

## 6. 下一步

最后两个环：

1. 54 模块基础层（db + models）；
2. form_renderer ↔ municipal_fillers。

优先看 `form_renderer ↔ municipal_fillers` 内部边，能否把小 helper 下沉；
54 模块基础层需要单独设计，不能和业务拆分混在一起。
