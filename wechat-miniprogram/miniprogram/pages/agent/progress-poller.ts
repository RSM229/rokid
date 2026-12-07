/** Agent 进度轮询（从 index.ts 拆出）。 */
import {
  AGENT_PROGRESS_404_GRACE_MS,
  AGENT_PROGRESS_POLL_INTERVAL_MS,
} from '../../constants/agent'
import { progressEventView, type AgentProgressEventView } from '../../services/agent-progress'

export interface ProgressTraceResponse {
  progress_events?: Array<Record<string, unknown>>
  latest_progress_sequence?: number
  status?: string
}

export interface ProgressPollerHost {
  fetchTrace(requestId: string, afterSequence: number): Promise<ProgressTraceResponse>
  onEvents(requestId: string, events: AgentProgressEventView[]): void
  onTerminal(requestId: string, statusCode?: number): void
  startedAt(requestId: string): number
  isLoading(): boolean
}

export interface ProgressPoller {
  start(requestId: string): void
  stop(): void
  poll(requestId: string): Promise<void>
  isActive(requestId: string): boolean
}

export function createProgressPoller(host: ProgressPollerHost): ProgressPoller {
  let timer: number | null = null
  let idlePolls = 0
  let delayMs = AGENT_PROGRESS_POLL_INTERVAL_MS
  let activeRequestId = ''
  let sequence = 0
  let inFlight = false

  async function poll(requestId: string): Promise<void> {
    if (!requestId || inFlight) return
    inFlight = true
    try {
      const response = await host.fetchTrace(requestId, sequence)
      const events = (response.progress_events || [])
        .map(progressEventView)
        .filter((item): item is AgentProgressEventView => item !== null)
        .sort((left, right) => left.sequence - right.sequence)
      for (const item of events) {
        host.onEvents(requestId, [item])
        sequence = Math.max(sequence, item.sequence)
      }
      sequence = Math.max(sequence, Number(response.latest_progress_sequence || 0))
      const hasTerminalEvent = (response.progress_events || []).some(item => item.terminal === true)
      const activeTurn = activeRequestId === requestId && host.isLoading()
      if (hasTerminalEvent || (!activeTurn && response.status && response.status !== 'running')) {
        host.onTerminal(requestId)
        if (activeRequestId === requestId) stop()
      } else if (activeRequestId === requestId) {
        idlePolls = events.length > 0 ? 0 : idlePolls + 1
        const factor = Math.min(4, Math.floor(idlePolls / 3) + 1)
        const delay = Math.min(5000, AGENT_PROGRESS_POLL_INTERVAL_MS * factor)
        if (delay !== delayMs) {
          delayMs = delay
          if (timer !== null) clearInterval(timer)
          timer = setInterval(() => {
            if (activeRequestId === requestId) void poll(requestId)
          }, delay) as unknown as number
        }
      }
    } catch (error) {
      const statusCode = (error as { statusCode?: number })?.statusCode
      if (statusCode === 404 || statusCode === 403) {
        const startedAt = host.startedAt(requestId)
        const elapsed = startedAt ? Date.now() - startedAt : Number.MAX_SAFE_INTEGER
        const isActive = activeRequestId === requestId
        if (!isActive || elapsed >= AGENT_PROGRESS_404_GRACE_MS) {
          stop()
          host.onTerminal(requestId, statusCode)
          return
        }
      }
      // 其余错误保留已收到事件，下一轮从断点续轮询。
    } finally {
      inFlight = false
    }
  }

  function start(requestId: string): void {
    stop()
    activeRequestId = requestId
    sequence = 0
    idlePolls = 0
    delayMs = AGENT_PROGRESS_POLL_INTERVAL_MS
    void poll(requestId)
    timer = setInterval(() => {
      if (activeRequestId === requestId) void poll(requestId)
    }, delayMs) as unknown as number
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer)
    timer = null
    idlePolls = 0
    delayMs = AGENT_PROGRESS_POLL_INTERVAL_MS
    activeRequestId = ''
    inFlight = false
  }

  return {
    start,
    stop,
    poll,
    isActive: (requestId: string) => activeRequestId === requestId,
  }
}
