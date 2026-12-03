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
