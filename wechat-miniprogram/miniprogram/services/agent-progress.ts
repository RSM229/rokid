/** 合并一条进度事件：同 eventId 覆盖，按 sequence/时间排序，返回新数组与标题。 */
export function upsertProgressEvent(
  events: AgentProgressEventView[],
  event: AgentProgressEventView,
): { events: AgentProgressEventView[]; headline: string } {
  const next = [...events]
  const existingIndex = next.findIndex(item => item.eventId === event.eventId)
  if (existingIndex >= 0) next[existingIndex] = { ...next[existingIndex], ...event }
  else next.push(event)
  next.sort((left, right) => {
    if (left.sequence > 0 && right.sequence > 0) return left.sequence - right.sequence
    return left.createdAt.localeCompare(right.createdAt)
  })
  const headline = [...next].reverse().find(item => item.status === 'running' || item.status === 'waiting')
    || next[next.length - 1]
  return { events: next, headline: headline?.title || '等待处理事件' }
}

/** 处理过程已耗时（秒），非负整数。 */
export function progressElapsedSeconds(startedAt: number, now: number = Date.now()): number {
  return Math.max(0, Math.floor((now - startedAt) / 1000))
}

export interface AgentProgressEventView {
  eventId: string
  sequence: number
  status: 'running' | 'completed' | 'failed' | 'waiting' | 'skipped' | string
  title: string
  detailText: string
  createdAt: string
  /** 思维链标记：think / tool / result（2026-11-27 材料收集链路） */
  chainKind?: string
  chainLabel?: string
}
const PROGRESS_FIELD_LABELS: Record<string, string> = {
  record_date: '业务日期', date: '日期', start_time: '开始时间', end_time: '结束时间',
  inspection_start_time: '巡视开始时间', inspection_end_time: '巡视结束时间',
  station_start_time: '旁站开始时间', station_end_time: '旁站结束时间',
  record_type: '记录类型', project: '项目', project_name: '项目', location: '地点',
  section: '工程部位', work_content: '工作内容', content: '内容', inspector: '检查人员',
  construction_unit: '施工单位', supervision_unit: '监理单位', weather: '天气',
  worker_count: '作业人数', material_name: '材料名称', material_spec: '规格型号',
  sample_date: '取样日期', acceptance_result: '验收结论', problems: '发现问题',
  treatment: '处理情况',
}

export function progressScalar(value: unknown): string {
  if (value == null) return ''
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value)
  try { return JSON.stringify(value) } catch { return String(value) }
}

function progressFieldEntries(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.slice(0, 24).flatMap((item: any) => {
    if (!item || typeof item !== 'object') return []
    const field = String(item.field || item.canonical || item.label || '').trim()
    const fieldValue = progressScalar(item.value).trim()
    if (!field || !fieldValue) return []
    const label = PROGRESS_FIELD_LABELS[field] || field
    const source = String(item.source || '').trim()
    return [`${label}：${fieldValue}${source ? `（${source}）` : ''}`]
  })
}

function progressDetailText(detail: unknown): string {
  if (!detail || typeof detail !== 'object' || Array.isArray(detail)) return progressScalar(detail).slice(0, 900)
  const data = detail as Record<string, unknown>
  const parts: string[] = []
  for (const key of ['facts', 'explicit_user_fields', 'recognized_fields', 'provided_fields', 'extra_fields']) {
    const entries = progressFieldEntries(data[key])
    if (entries.length) parts.push(entries.join('；'))
  }
  for (const key of ['observation', 'ocr_text', 'text_excerpt', 'file_excerpt', 'error', 'degraded_reason']) {
    const value = progressScalar(data[key]).trim()
    if (value) parts.push(value)
  }
  const labels: Record<string, string> = {
    model: '模型', intent: '意图', action: '动作', proposed_action: '模型候选动作',
    record_type: '记录类型', proposed_record_type: '模型候选类型', form: '表式',
    file_name: '文件', filename: '文件', extracted_characters: '提取字符数',
    image_index: '图片序号', image_count: '图片数', file_count: '文件数',
    evidence_count: '证据数', recognized: '识别到字段', available: '服务可用',
    has_json_result: '结构化结果', missing_fields: '待补字段', created_id: '创建编号',
    created_ids: '创建编号', media_id: '资料编号', status: '状态',
    page_count: '页数', candidate_count: '候选事项数', event_count: '事项数',
    item_count: '字段数', duration_ms: '耗时毫秒', file_type: '文件类型',
    count: '数量', ok: '成功数', tools: '工具', tool_calls: '工具调用',
  }
  const tools = data.tools
  if (Array.isArray(tools) && tools.length) {
    parts.push(`工具：${tools.map(item => String(item)).join('、')}`)
  }
  const toolCalls = Number(data.tool_calls || 0)
  if (toolCalls > 0) parts.push(`工具调用：${toolCalls}`)
  for (const [key, label] of Object.entries(labels)) {
    if (key === 'tools' || key === 'tool_calls') continue
    if (data[key] == null || data[key] === '') continue
    const value = progressScalar(data[key])
    if (value && !parts.some(part => part.includes(`${label}：`))) parts.push(`${label}：${value}`)
  }
  if (!parts.length) {
    if (Object.keys(data).every(key => key === 'tool_calls' && !Number(data[key]))) return ''
    const rest = Object.fromEntries(
      Object.entries(data).filter(([key]) => !key.startsWith('chain_') && key !== 'response_excerpt'),
    )
    if (!Object.keys(rest).length) return ''
    return JSON.stringify(rest).slice(0, 900)
  }
  return parts.join(' · ').slice(0, 1200)
}

export function progressEventView(raw: Record<string, unknown>): AgentProgressEventView | null {
  const eventId = String(raw.event_id || raw.eventId || '').trim()
  if (!eventId) return null
  const created = String(raw.created_at || raw.createdAt || '')
  const parsed = created ? new Date(created) : new Date()
  const createdAt = Number.isNaN(parsed.getTime())
    ? created
    : `${String(parsed.getHours()).padStart(2, '0')}:${String(parsed.getMinutes()).padStart(2, '0')}:${String(parsed.getSeconds()).padStart(2, '0')}`
  const detail = (raw.detail && typeof raw.detail === 'object' && !Array.isArray(raw.detail))
    ? raw.detail as Record<string, unknown>
    : {}
  return {
    eventId,
    sequence: Number(raw.sequence || 0),
    status: String(raw.status || 'completed'),
    title: String(raw.title || raw.name || '处理事件'),
    detailText: progressDetailText(raw.detail),
    createdAt,
    chainKind: String(detail.chain_kind || ''),
    chainLabel: String(detail.chain_label || ''),
  }
}

export interface ProgressMetricsInput {
  runMeta?: {
    steps?: number
    tool_calls?: number
    elapsed_ms?: number
    context_tokens?: number
    context_ratio?: number | null
    compacted?: boolean
    compaction_count?: number
  } | null
  usage?: {
    total_tokens_total?: number
    cache_reported?: boolean
    cache_ratio?: number | null
  } | null
  progressEvents?: unknown[]
  progressElapsedSeconds?: number
  progressTerminal?: unknown
}

function formatTokenCount(value: number): string {
  const count = Math.max(0, Math.round(value))
  if (count >= 10000) return `${Math.round(count / 1000)}k`
  if (count >= 1000) return `${(count / 1000).toFixed(1)}k`
  return String(count)
}

/** 运行态元信息：只显示真实存在的字段，没有 usage/context 就不编。 */
export function progressMetricsText(message: ProgressMetricsInput): string {
  const parts: string[] = []
  const meta = message.runMeta
  const steps = meta?.steps || (message.progressEvents || []).length
  if (steps > 0) parts.push(`${steps} 步`)
  if (meta?.tool_calls) parts.push(`${meta.tool_calls} 工具`)
  const elapsed = meta?.elapsed_ms
    ? Math.max(1, Math.round(meta.elapsed_ms / 1000))
    : (message.progressElapsedSeconds || 0)
  if (elapsed > 0) parts.push(`${elapsed}s`)
  const usage = message.usage
  if (usage?.total_tokens_total) parts.push(`本轮 ${formatTokenCount(usage.total_tokens_total)} tok`)
  if (usage?.cache_reported && usage.cache_ratio != null) {
    parts.push(`缓存命中 ${Math.round(usage.cache_ratio * 100)}%`)
  }
  if (meta?.context_tokens) parts.push(`上下文 ${formatTokenCount(meta.context_tokens)} tok`)
  if (meta?.context_ratio != null) parts.push(`占 ${Math.round(meta.context_ratio * 100)}%`)
  if (meta?.compacted) {
    parts.push(meta.compaction_count && meta.compaction_count > 1
      ? `已压缩 ${meta.compaction_count} 次`
      : '已压缩')
  }
  return parts.join(' · ')
}
