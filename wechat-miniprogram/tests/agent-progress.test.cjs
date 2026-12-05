const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const source = fs.readFileSync(path.join(__dirname, '../miniprogram/services/agent-progress.ts'), 'utf8')
const js = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText
const box = { exports: {} }
new Function('exports', 'module', 'require', js)(box.exports, box, require)
const { progressEventView } = box.exports

test('answer excerpt is never rendered inside the thinking trace', () => {
  const view = progressEventView({
    event_id: 'e1', status: 'completed', title: '处理完成',
    detail: { response_excerpt: '**正文** 这是回答', tools: ['a', 'b'] },
    created_at: '2026-12-06T00:00:00',
  })
  assert.ok(view)
  assert.doesNotMatch(view.detailText, /\*\*正文\*\*/)
  assert.match(view.detailText, /工具：a、b/)
})

test('zero tool_calls detail does not render raw JSON', () => {
  const view = progressEventView({
    event_id: 'e2', status: 'running', title: '第 1 步：模型正在判断下一步',
    detail: { tool_calls: 0 }, created_at: '2026-12-06T00:00:00',
  })
  assert.ok(view)
  assert.equal(view.detailText, '')
})

test('tool detail renders readable text', () => {
  const view = progressEventView({
    event_id: 'e3', status: 'completed', title: '工具结果',
    detail: { count: 2, ok: 2 }, created_at: '2026-12-06T00:00:00',
  })
  assert.ok(view)
  assert.match(view.detailText, /数量：2/)
  assert.match(view.detailText, /成功数：2/)
})
