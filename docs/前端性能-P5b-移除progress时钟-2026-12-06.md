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

## 4. 真机复测（新 bundle）

重连真机调试后，同一台 realme RMX3366：

```
SAMPLE_N 16
messages[13] 7 次
GAP 105ms, 1114ms, 20,849ms
MAX_MS 48.19ms
STORAGE 29,402B / 21.19ms
```

对比旧 bundle：

```
旧：SAMPLE_N 66，messages[15] 57 次，严格 ~1000ms 间隔
新：SAMPLE_N 16，messages[13] 7 次，间隔 105ms/1.1s/20.8s
```

结论：

- 每秒 clock setData **已消失**；
- 剩余更新来自真实 progress 事件/终态；
- 修复在物理手机生效。

## 5. 仍未解决

- storage 仍同步写：真机 21–30ms；
- 没有 FPS；
- 没有弱网/冷启动；
- 其他页面 WXML 全量编译。

## 6. 提交

见本轮 commit。
