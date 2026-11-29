# 工作台 E2E 自动化（看得见的测试）

用微信开发者工具的自动化接口，像真人一样在工作台输入、点发送、看回复，每一步截图，最后生成 `artifacts/<时间>/report.html`。

## 一次性准备

1. 打开微信开发者工具，进入本项目 `D:/xm/rokid/wechat-miniprogram`，确认已登录、能看到工作台。
2. 菜单：设置 → 安全设置 → 打开「服务端口」。
3. 本目录已装好依赖（`miniprogram-automator`）。

## 运行

双击 `run.bat`，或：

```bash
cd D:/xm/rokid/wechat-miniprogram/e2e
node runner.cjs
```

运行过程中开发者工具里会实时看到：输入「记录工作」→ 发送 → 追问；「记录日常巡视」→ 追问部位；「2026/11/27 16:41 日常巡视 内围排水沟」→ 回显；「确认生成工作记录」→ 生成；最后打开工作记录页。

## 看结果

- 截图与报告：`e2e/artifacts/<运行时间>/`
- `report.html`：每条动作、断言结果、对应截图

## 命令参数（可选）

| 环境变量 | 说明 |
| --- | --- |
| `MP_CLI` | 开发者工具 cli.bat 路径（默认 Program Files (x86)） |
| `MP_PROJECT` | 小程序项目路径 |
| `MP_AUTO_PORT` | 自动化端口，默认 9420 |
| `MP_WS` | 已有 wsEndpoint 时直接连接，不再 launch |

## 常见问题

- 报「当前不在工作台页面」：开发者工具里没登录，先登录再跑。
- 报连接失败 / 端口拒绝：确认「服务端口」已打开；或先关闭开发者工具再运行，让脚本自己拉起。
- 找不到 `.chat-textarea` / `.send-fab`：页面结构改了，更新 `runner.cjs` 里的选择器。
