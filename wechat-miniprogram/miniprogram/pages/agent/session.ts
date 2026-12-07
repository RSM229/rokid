/** Agent 页会话 id / 历史存储 key（从 index.ts 拆出）。 */
import { config } from '../../config'

const LEGACY_HISTORY_KEY = `gdjl_${config.storageScope}_chat_history`

export function conversationIdFor(sessionId: number): string {
  return sessionId ? `wx-${sessionId}` : ''
}

export function historyStorageKey(userId?: number): string {
  return `${LEGACY_HISTORY_KEY}_${userId || 'anonymous'}`
}

export function sessionIdFromConversationId(conversationId: string): number {
  const match = /(\d+)$/.exec(conversationId || '')
  const parsed = match ? Number(match[1]) : 0
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : Date.now()
}
