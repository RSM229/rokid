# W7：NameError 回归测试 patch 目标修正（2026-12-07）

## 1. 问题

`test_nameerror_regression.FillUnitsAcrossRowTests` 一直失败：

```
AssertionError: 0 != 2 : 共享 tc 未被去重，实际填了 0 格
```

不是业务去重失效，而是测试 patch 打错对象：

- `_fill_units_across_row` 定义在 `app/services/docx_cells.py`；
- 它内部调用 `docx_cells._fill_date_cell`；
- 测试 patch 的是 `form_renderer._fill_date_cell`（只是 re-export alias），
  所以真实调用没有被拦截，`filled` 始终为空。

## 2. 修复

测试改为 patch 实际实现模块：

```python
from app.services import docx_cells as dc
orig = dc._fill_date_cell
dc._fill_date_cell = ...
```

业务代码未改。

## 3. 验证

```
python -m pytest tests/test_nameerror_regression.py -q
4 passed
```

原来：

```
2 failed, 2 passed
```

## 4. 边界

- 只修测试 patch 目标；
- `form_renderer._fill_date_cell` 仍是旧 alias，保留兼容；
- 不改变 docx 填充行为。
