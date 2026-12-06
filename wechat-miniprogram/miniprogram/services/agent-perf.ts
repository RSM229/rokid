/**
 * 前端性能采样器（P0）。
 *
 * 默认关闭；在开发者工具/真机执行：
 *   wx.setStorageSync('gdjl_agent_perf_debug', '1')
 * 再进 Agent 页面，即可记录 setData/storage。
 * 不改变业务数据，只记录采样。
 */
export interface AgentPerfSample {
  kind: string
  bytes: number
  ms: number
  detail: Record<string, unknown>
  at: number
}

const PERF_FLAG = 'gdjl_agent_perf_debug'
const samples: AgentPerfSample[] = []
let enabledCache: boolean | null = null

export function perfEnabled(): boolean {
  if (enabledCache !== null) return enabledCache
  try {
    enabledCache = wx.getStorageSync(PERF_FLAG) === '1'
  } catch {
    enabledCache = false
  }
  return enabledCache
}

export function resetPerfEnabledCache(): void {
  enabledCache = null
}

export function perfNow(): number {
  try {
    const perf = (wx as unknown as { getPerformance?: () => { now: () => number } }).getPerformance?.()
    if (perf) return perf.now()
  } catch {
    // fallback
  }
  return Date.now()
}

export function perfBytes(value: unknown): number {
  try {
    const text = typeof value === 'string' ? value : JSON.stringify(value)
    // 近似 UTF-8 字节数；避免依赖 TextEncoder。
    return encodeURIComponent(text || '').replace(/%[0-9A-F]{2}/g, 'x').length
  } catch {
    return 0
  }
}

export function recordAgentPerf(
  kind: string,
  bytes: number,
  ms: number,
  detail: Record<string, unknown> = {},
): void {
  if (!perfEnabled()) return
  samples.push({ kind, bytes, ms, detail, at: Date.now() })
  if (samples.length > 200) samples.shift()
}

export function agentPerfSnapshot(): AgentPerfSample[] {
  return samples.slice()
}

export function resetAgentPerf(): void {
  samples.length = 0
}
