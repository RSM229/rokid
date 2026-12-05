# 性能/测试：Prometheus registry 修复（2026-12-06）

## 1. 根因

全量测试多次导入 `app.main`，`app/services/metrics.py` 在模块顶层向 Prometheus **默认 registry** 注册 `gdjl_*`。第二次导入报：

```
ValueError: Duplicated timeseries in CollectorRegistry:
{'gdjl_http_requests', 'gdjl_http_requests_total', 'gdjl_http_requests_created'}
```

导致 22 个测试模块 `unittest.loader._FailedTest`。

## 2. 修复

metrics 使用独立 registry：

```python
METRICS_REGISTRY = CollectorRegistry()
ProcessCollector(registry=METRICS_REGISTRY)
Counter(..., registry=METRICS_REGISTRY)
...
generate_latest(METRICS_REGISTRY)
```

效果：

- 重复导入不再与默认 registry 冲突；
- `/metrics` 仍输出 gdjl + process 指标；
- 3 副本重启后 healthy，metrics 正常。

## 3. 全量测试变化

修复前：

```
742 tests
27 failures / 83 errors
```

修复后：

```
771 tests
44 failures / 29 errors
```

解释：

- loader errors 47→29；更多测试模块能加载并执行（771 vs 742）；
- 新执行的测试暴露出 44 failures；
- 仍不是全绿。

另外修复 `test_record_fields_repair` 的路径假设：

```python
tempfile.TemporaryDirectory(dir=Path(__file__).parents[4] / ...)
```

容器 `/app/tests` 没有 4 层父目录，41 errors；改为普通 `TemporaryDirectory()` 后该模块 41 errors → 1 failure/1 error。

## 4. 仍未完成

- 全量测试 44 failures/29 errors；
- 失败集中在环境依赖/知识库模板/业务断言，未逐条 triage；
- metrics registry 修复未单独单测；
- Alertmanager 通知仍是本地 sink；
- 前端 HTTP 合并未做。
