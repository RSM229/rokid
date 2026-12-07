const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

function loadWriter() {
  const source = fs.readFileSync(
    path.join(__dirname, '../miniprogram/pages/agent/progress-writer.ts'),
    'utf8',
  )
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019 },
  }).outputText
  const mod = { exports: {} }
  new Function('exports', 'require', 'module', '__filename', '__dirname', output)(
    mod.exports, require, mod, 'progress-writer.js', __dirname,
  )
  return mod.exports
}

test('progress writer batches non-terminal events', async () => {
  const { createProgressWriter } = loadWriter()
  const batches = []
  const persisted = []
  const writer = createProgressWriter({
    sendBatch: async (requestId, events) => {
      batches.push({ requestId, events })
      return events.map(event => ({ event_id: event.event_id }))
    },
    onPersisted: (requestId, raw) => persisted.push([requestId, raw.event_id]),
  })
  const first = writer.report('r1', {
    event_id: 'e1', stage: 's', status: 'running', title: 't', detail: {}, terminal: false,
  })
  const second = writer.report('r1', {
    event_id: 'e2', stage: 's', status: 'running', title: 't', detail: {}, terminal: false,
  })
  await Promise.all([first, second])
  assert.equal(batches.length, 1)
  assert.equal(batches[0].requestId, 'r1')
  assert.equal(batches[0].events.length, 2)
  assert.deepEqual(persisted, [['r1', 'e1'], ['r1', 'e2']])
})

test('progress writer flushes terminal event immediately', async () => {
  const { createProgressWriter } = loadWriter()
  let calls = 0
  const writer = createProgressWriter({
    sendBatch: async (_requestId, events) => {
      calls += 1
      return events.map(event => ({ event_id: event.event_id }))
    },
    onPersisted: () => {},
  })
  await writer.report('r2', {
    event_id: 'e3', stage: 'result', status: 'completed', title: 'done', detail: {}, terminal: true,
  })
  assert.equal(calls, 1)
})

test('progress writer never rejects when batch write fails', async () => {
  const { createProgressWriter } = loadWriter()
  const writer = createProgressWriter({
    sendBatch: async () => { throw new Error('network down') },
    onPersisted: () => { throw new Error('should not persist') },
  })
  await writer.report('r3', {
    event_id: 'e4', stage: 's', status: 'running', title: 't', detail: {}, terminal: true,
  })
})
