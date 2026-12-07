const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

function loadPoller() {
  const source = fs.readFileSync(
    path.join(__dirname, '../miniprogram/pages/agent/progress-poller.ts'),
    'utf8',
  )
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019 },
  }).outputText
  const mod = { exports: {} }
  const fakeRequire = id => {
    if (id.includes('constants/agent')) {
      return { AGENT_PROGRESS_POLL_INTERVAL_MS: 20, AGENT_PROGRESS_404_GRACE_MS: 50 }
    }
    if (id.includes('services/agent-progress')) {
      return {
        progressEventView: raw => ({
          eventId: String(raw.event_id || ''),
          sequence: Number(raw.sequence || 0),
          status: String(raw.status || 'completed'),
          title: String(raw.title || ''),
          detailText: '',
          createdAt: '',
        }),
      }
    }
    throw new Error(`unexpected require: ${id}`)
  }
  new Function('exports', 'require', 'module', '__filename', '__dirname', output)(
    mod.exports, fakeRequire, mod, 'progress-poller.js', __dirname,
  )
  return mod.exports
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))

test('terminal event stops polling and notifies once', async () => {
  const { createProgressPoller } = loadPoller()
  let fetches = 0
  let terminals = 0
  const events = []
  const poller = createProgressPoller({
    fetchTrace: async () => {
      fetches += 1
      return {
        progress_events: [{ event_id: 'e1', sequence: 1, terminal: true }],
        latest_progress_sequence: 1,
        status: 'completed',
      }
    },
    onEvents: (_requestId, items) => events.push(...items),
    onTerminal: () => { terminals += 1 },
    startedAt: () => Date.now(),
    isLoading: () => true,
  })
  poller.start('r1')
  await sleep(80)
  const settled = fetches
  assert.equal(terminals, 1)
  assert.equal(events.length, 1)
  await sleep(50)
  assert.equal(fetches, settled, 'terminal 后不应继续轮询')
})

test('403 stops polling and reports status', async () => {
  const { createProgressPoller } = loadPoller()
  const codes = []
  const poller = createProgressPoller({
    fetchTrace: async () => { throw Object.assign(new Error('forbidden'), { statusCode: 403 }) },
    onEvents: () => {},
    onTerminal: (_requestId, statusCode) => codes.push(statusCode),
    startedAt: () => 0,
    isLoading: () => true,
  })
  poller.start('r2')
  await sleep(80)
  assert.deepEqual(codes, [403])
})

test('non-terminal errors keep polling', async () => {
  const { createProgressPoller } = loadPoller()
  let fetches = 0
  const poller = createProgressPoller({
    fetchTrace: async () => {
      fetches += 1
      throw Object.assign(new Error('network'), { statusCode: 500 })
    },
    onEvents: () => {},
    onTerminal: () => { throw new Error('should not terminal') },
    startedAt: () => Date.now(),
    isLoading: () => true,
  })
  poller.start('r3')
  await sleep(80)
  poller.stop()
  assert.ok(fetches >= 2, '非 404/403 应继续轮询')
})
