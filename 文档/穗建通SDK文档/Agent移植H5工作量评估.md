# 监理通 AI Agent 移植到 H5 工作量评估

> 生成日期：2026-11-19
> 背景：用户问"H5 能不能当穗建通服务窗"——H5 经办功能可复用，但缺小程序的 AI 智能体（agent）这层。本文评估把 agent 移植到 H5 的成本。
> 对照源：`wechat-miniprogram/miniprogram/pages/agent/` ←→ `mobile-h5/`

## 一、结论先行

**能移植，且不需要动后端**——后端 agent 接口已完整存在（38 个路由，含规划/审查/执行/偏好/记忆），前端通信用的还是非流式 `/agent/chat` + 轮询，浏览器 `fetch` 可直接复刻，无需搭 SSE。

**但这是本项目迄今最大的单项前端工作**：agent 页 5708 行 TS + 705 行 WXML + 618 行 WXSS，215 处 `setData`，oton 品牌 AI 对话/规划卡/证据审查等复杂交互。粗估 **15–25 人日**（1 人全时约 3–5 周），取决于做到什么还原度。

## 二、可复用 vs 必须重写

| 层 | 内容 | 状态 | 说明 |
|---|---|---|---|
| **后端** | `app/routers/agent.py` 38 路由 + `app/services/agent_*.py`（规划/执行/审查/工具/运行时） | ✅ 零改动 | 全部接口现成，H5 直接 HTTP 调用 |
| **核心业务逻辑** | `work-review.ts` 973 行（审查计划/事件编辑/证据拆分合并分配等 20+ 函数） | ✅ 可直接搬 | 全文无 `wx.*` 依赖，纯 TS 数据操作，改 import 路径即可 |
| **辅助 services** | `agent-execution.ts`(51) / `modelCatalog.ts`(89) / `session.ts`(56) / `upload.ts`(175) | ⚠️ 部分改 | 前三个纯逻辑/HTTP 可直接搬；`upload.ts` 的 `wx.uploadFile` 要换成 H5 `FormData` |
| **UI 层** | 5708 行 index.ts + 1323 行 wxml/wxss | ❌ 全部重写 | 小程序模板/组件 → Vue 3 组件，无自动转换 |
| **原生能力** | 录音、TTS 播放、文件选择、图片预览、剪贴板 | ❌ 找 Web 替代 | 见第四节 |

## 三、分模块工时估算

| 模块 | 内容 | 估算 |
|---|---|---|
| 1. 对话主干 | 消息收发、会话列表/历史、撤销、偏好、推荐用途、drafts | 4–6 人日 |
| 2. 流式/轮询执行 | 非流式 chat + execution 轮询恢复（复刻 `waitForAgentExecution`） | 1 人日 |
| 3. 审查计划工作台 | 规划卡、确认/执行、事件增删改、证据拆分合并分配冲突检测（复用 work-review.ts） | 5–8 人日 |
| 4. 媒体与语音 | 录音(`MediaRecorder`)、文件上传(`FormData`)、TTS 播放(`Audio`)、图片预览 | 2–3 人日 |
| 5. 内联记录表单 | agent 内直接建巡视/验收/见证/旁站/平行检验等 7 类记录的表单 | 2–3 人日 |
| 6. 联调与兼容 | 与后端联调、X5 老内核 ES2015 构建验证、UI 走查 | 1–2 人日 |
| **合计** | | **15–23 人日** |

## 四、原生 → Web 能力映射

| 小程序 API | 出现次数 | Web 替代 | 难度 |
|---|---|---|---|
| `wx.showToast/showModal/showLoading/hideLoading` | 46+8+5+6 | Vant `Toast`/`Dialog`/`Notify`（H5 已引入 Vant 4） | 低，直接映射 |
| `wx.navigateTo/redirectTo` | 12+3 | vue-router `push`/`replace`（已有） | 低 |
| `wx.getStorageSync/setStorageSync` | 4+3 | `localStorage` / Pinia（已有） | 低 |
| `wx.chooseMedia/chooseMessageFile` | 4+3 | `<input type=file multiple>` + `FormData` | 中 |
| `wx.uploadFile` | 7 | axios `post(FormData)`（client.ts 已有 axios） | 中 |
| `wx.getRecorderManager` 录音 | 1 | `MediaRecorder` API（X5 内核需降级/确认支持） | 中高 |
| `wx.createInnerAudioContext` TTS 播放 | 1 | `new Audio(url)`（后端 `/local/tts/synthesize` 已产出 audio_url） | 低 |
| `wx.previewImage/setClipboardData/openSetting/getWindowInfo/getSetting/authorize` | 各 1–2 | Vant ImagePreview / `navigator.clipboard` / 浏览器权限 API | 低 |

## 五、决定工作量的三个变量

1. **还原度**：做到"经办可用"（对话+建记录+审查计划主干）约 12–15 人日；做到"与小程序逐像素一致 + 全部交互细节"接近 23 人日。建议先做主干。
2. **语音体验**：`MediaRecorder` 在穗建通 X5 老内核上支持度不确定。若老内核不可用，需降级为"后端 ASR + 文件上传"或接受"服务窗内不录音"。这是最大的技术不确定点。
3. **审查计划工作台复杂度**：`work-review.ts` 973 行逻辑能直接搬，但配套的规划卡 UI 是 agent 页里最复杂的部分（事件/证据樹增删改、冲突检测可视化）。这部分 UI 占估算的大头。

## 六、与"服务窗"决策的关系

- 如果服务窗目标只是**让监理员填记录/查隐患/看待办** → 现有 H5 已够，无需移植 agent。
- 如果服务窗目标包含**眼镜语音一句话建记录、AI 审查计划**这个核心卖点 → 必须移植，15–23 人日，且语音链路在 X5 内核上有风险。
- 中间方案：先把 `work-review.ts` + 对话主干搬过去（约 10 人日）做到"文字对话建记录 + 审查计划"，语音留到第二阶段。

## 七、下一步建议

1. 产品先定服务窗要不要 AI 能力、要不要语音——这决定做 12 人日还是 23 人日。
2. 若做，先在 mobile-h5 里搭一个 `/agent` 路由 + 对话主干，用 `/agent/chat` 非流式接口跑通"聊几句建出一条巡视记录"的最小闭环，验证 X5 内核兼容性。
3. 语音（MediaRecorder）单独做技术验证，失败则降级为文件上传 + 后端 ASR。
