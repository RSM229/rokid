const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const root = path.join(__dirname, '../miniprogram/pages/agent')
const page = [
  fs.readFileSync(path.join(root, 'index.ts'), 'utf8'),
  fs.readFileSync(path.join(__dirname, '../miniprogram/services/agent-progress.ts'), 'utf8'),
].join('\n')
const template = fs.readFileSync(path.join(root, 'index.wxml'), 'utf8')
const styles = fs.readFileSync(path.join(root, 'index.wxss'), 'utf8')

test('run trace is typographic, not a card', () => {
  assert.match(template, /class="run-trace /)
  assert.match(template, /run-trace-spinner/)
  assert.match(template, /run-trace-meta/)
  assert.doesNotMatch(template, /class="agent-progress /)
  const block = styles.match(/\.run-trace \{[^}]*\}/)?.[0] || ''
  assert.doesNotMatch(block, /border:|box-shadow:|background:/)
})

test('terminal trace uses completion headline and static check', () => {
  assert.match(page, /progressHeadline: title/)
  assert.match(template, /item\.progressMetrics \|\| !item\.progressTerminal/)
  assert.match(template, /wx:if="\{\{item\.progressRequestId && \(item\.progressEvents\.length \|\| item\.progressMetrics/)
  assert.match(page, /progressTerminal: true,[\s\S]{0,120}progressHeadline: '本轮已完成'/)
  assert.match(template, /wx:if="\{\{!item\.progressTerminal\}\}" class="run-trace-spinner"/)
  assert.match(template, /wx:else class="run-trace-check"/)
  assert.match(styles, /@keyframes run-spin/)
})

test('trace metrics only show reported cache and real context', () => {
  assert.match(page, /usage\?\.cache_reported && usage\.cache_ratio != null/)
  assert.match(page, /meta\?\.context_tokens/)
  assert.match(page, /meta\?\.context_ratio != null/)
  assert.match(page, /meta\?\.compacted/)
  assert.match(page, /已压缩/)
  assert.match(page, /prompt_tokens_total/)
  assert.match(page, /context_tokens/)
})

test('usage and run meta survive response mapping and history restore', () => {
  assert.match(page, /usage: result\.usage \|\| undefined/)
  assert.match(page, /runMeta: result\.run_meta \|\| undefined/)
  assert.match(page, /result\.progress_events/)
  assert.match(page, /raw\.response\.progress_events/)
  assert.match(page, /progressEvents,/)
  assert.match(page, /return this\.agentReplyToMessage\(response\)/)
})

test('runtime completion merges progress instead of overwriting it', () => {
  assert.match(page, /this\.addMessage\(assistant\)/)
  assert.doesNotMatch(page, /this\.setData\(\{ messages: \[\.\.\.messages, assistant\] \}\)/)
})
