/**
 * 小程序 Agent 接口与超时常量。
 *
 * 之前 /agent/chat、/agent/runtime/chat 和 180s/300s/120s 超时散落在
 * pages/agent/index.ts 的多个调用点；集中到这里，改后端路径或调超时只改一处。
 */
export const AGENT_CHAT_ENDPOINT = '/agent/chat'
export const AGENT_RUNTIME_CHAT_ENDPOINT = '/agent/runtime/chat'

/** 旧 /agent/chat 主链路 */
export const AGENT_CHAT_TIMEOUT_MS = 180000
/** runtime 附件/工具循环链路 */
export const AGENT_RUNTIME_TIMEOUT_MS = 300000
/** 提案确认、执行等长操作 */
export const AGENT_LONG_TIMEOUT_MS = 120000

/** 处理过程轮询间隔 / 计时刷新间隔 */
export const AGENT_PROGRESS_POLL_INTERVAL_MS = 1200
export const AGENT_PROGRESS_CLOCK_INTERVAL_MS = 1000
/** 新建轮次首个 GET 早于 POST 建追踪的竞态宽限 */
export const AGENT_PROGRESS_404_GRACE_MS = 8000
/** 页面恢复时，超过该时长未终态的轮次不再轮询 */
export const AGENT_PROGRESS_RESUME_FRESH_MS = 3 * 60 * 1000
