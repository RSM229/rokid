/** Agent 进度事件批量写入队列（从 index.ts 拆出）。 */
export interface ProgressWritePayload {
  event_id: string
  stage: string
  status: string
  title: string
  detail: Record<string, unknown>
  terminal: boolean
}

export interface ProgressWriterHost {
  sendBatch(
    requestId: string,
    events: ProgressWritePayload[],
  ): Promise<Array<Record<string, unknown>>>
  onPersisted(requestId: string, raw: Record<string, unknown>): void
}

export interface ProgressWriter {
  report(requestId: string, payload: ProgressWritePayload): Promise<void>
  flush(): Promise<void>
}

interface PendingWrite {
  requestId: string
  payload: ProgressWritePayload
  resolve: () => void
}

export function createProgressWriter(host: ProgressWriterHost): ProgressWriter {
  let queue: Promise<void> = Promise.resolve()
  let pending: PendingWrite[] = []
  let timer: number | null = null

  async function flush(): Promise<void> {
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
    const batch = pending
    pending = []
    if (!batch.length) return
    const groups = new Map<string, PendingWrite[]>()
    for (const item of batch) {
      const list = groups.get(item.requestId) || []
      list.push(item)
      groups.set(item.requestId, list)
    }
    const write = queue.catch(() => undefined).then(async () => {
      for (const [requestId, items] of groups) {
        try {
          const events = await host.sendBatch(requestId, items.map(item => item.payload))
          for (const raw of events) host.onPersisted(requestId, raw)
        } catch {
          // 进度持久化失败不影响本轮业务结果。
        } finally {
          for (const item of items) item.resolve()
        }
      }
    })
    queue = write.then(() => undefined, () => undefined)
    await write.catch(() => undefined)
  }

  return {
    report(requestId: string, payload: ProgressWritePayload): Promise<void> {
      return new Promise<void>(resolve => {
        pending.push({ requestId, payload, resolve })
        if (payload.terminal) {
          void flush()
        } else if (timer === null) {
          timer = setTimeout(() => {
            timer = null
            void flush()
          }, 60) as unknown as number
        }
      })
    },
    flush,
  }
}
