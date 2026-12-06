# 后端优化 Round 4：tool schema 裁剪 warm A/B（2026-12-06）

## 1. 方法

在 backend 容器内直接调用 `model_gateway.chat_completion`，绕开 HTTP/DB：

- 同一 system prompt；
- 同一 user：`只回复OK`；
- 全量 35 tools vs 裁剪 30 tools（无附件）；
- `thinking=False`、`max_tokens=2`、temperature 0；
- 先 warmup 一次 trimmed，再交替 full/trim 各 6 次。

## 2. 结果

```
TOOLS 35 30
WARM 896.7ms
FULL_P50 776.9ms  MIN 727.1ms
TRIM_P50 682.9ms  MIN 624.7ms
```

逐次：

```
FULL 759.0 / TRIM 851.6
FULL 934.0 / TRIM 624.7
FULL 1021.2 / TRIM 648.1
FULL 727.1 / TRIM 1128.7
FULL 758.3 / TRIM 664.8
FULL 794.8 / TRIM 701.0
```

## 3. 结论

- 模型阶段 p50：**776.9 → 682.9ms，约 -12.1%**；
- min：727.1 → 624.7ms，约 -14.1%；
- 交替采样降低 provider 漂移影响，但仍有单次 1128.7ms 离群；
- 这是 **模型调用阶段**，不含 HTTP/DB/序列化；
- 全链路 wall 尚未做严格 A/B，不能直接外推 2.4s→0.7s。

## 4. 判定

Round 2 的无附件 schema 裁剪：

- prompt tokens 确定 **-11.2%**；
- 模型 warm p50 约 **-12.1%**；
- 方向一致，保留；
- 全链路收益仍标 **INCONCLUSIVE**（HTTP/DB 未隔离 A/B）。

## 5. 提交

见本轮 commit。
