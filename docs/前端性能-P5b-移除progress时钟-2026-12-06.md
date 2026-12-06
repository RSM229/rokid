# 前端 P5b：移除 progress 秒级 clock setData（2026-12-06）

## 1. 真机发现

物理手机（realme RMX3366 / Android 11）真机采样：

```
一次 60s 轮次：
setData 样本 60+
其中 messages[13] / messages[15] 约 57 次
每次 20–69ms
storage sync 24–36ms
```

原因：

- `progressClockTimer` 每 1s 更新 `progressElapsedSeconds`；
- WXML 不直接读这个字段；
- `progressMetrics` 只在事件/合并时计算；
- 所以每秒 setData 是**无效主线程更新**。

## 2. 改动

删除 `progressClockTimer`：

- 不再每 1s `updateAgentProgressMessage`；
- 删除 `AGENT_PROGRESS_CLOCK_INTERVAL_MS` import；
- 删除 `progressElapsedSeconds` 函数 import；
- 保留最终 elapsed 字段/merge 逻辑。

## 3. 验证

```
typecheck -> 通过
tests -> 224/224
```

## 4. 尚未验证

- 手机当前仍运行旧 bundle，采样仍有 57 次/秒；
- 需要 IDE 重新编译/真机重载后复测；
- 未证明新 bundle 在手机上无每秒更新；
- storage 仍是同步写（真机 24–36ms）。

## 5. 提交

见本轮 commit。
