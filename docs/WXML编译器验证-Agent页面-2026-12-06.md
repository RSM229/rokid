# WXML 编译器验证：Agent 页面（2026-12-06）

## 1. 为什么

之前 P3a 的 `block wx:for` + `wx:if` 只做了标签平衡，没有真正编译。  
微信开发者工具服务端口关闭，CLI/automator 用不了，但安装目录内有独立编译器：

```
C:\Program Files (x86)\Tencent\微信web开发者工具\resources\app.asar.unpacked\node_modules\wcc-exec\wcc.exe
...\wcsc.exe
```

## 2. 结果

Agent 页面：

```
wcc -d pages/agent/index.wxml   -> EXIT 0, 459,114 bytes
wcsc -d pages/agent/index.wxss  -> EXIT 0, 291,648 bytes
```

说明：

- `block wx:for` 包裹 `view wx:if` 的语法通过编译；
- WXML 生成物正常；
- WXSS 生成物正常。

## 3. 其他页面

全量扫描：

```
WXML 35 个，1 个失败（components/glass-nav-bar）
WXSS 37 个，8 个失败
```

失败原因：

```
../../utils/large-title.wxs not found
../../styles/cell-list.wxss not found
```

这些文件实际存在，是 standalone `wcc/wcsc` 对 include 相对路径的解析限制，不一定是代码错误。  
没有把它们算作“编译全绿”。

## 4. 边界

- 这是单文件编译器，不是开发者工具完整工程构建；
- 没有跑 WXML 运行时渲染；
- 没有真机；
- 其他页面 include 失败未逐个解决。

## 5. 结论

Agent 页面的 WXML 结构现在有编译器证据，不再是“标签平衡猜测”。  
P3a 的语法风险降级，但真机显示/FPS 仍 INCONCLUSIVE。
