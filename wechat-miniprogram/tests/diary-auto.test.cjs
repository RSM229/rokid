const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const root = path.join(__dirname, '../miniprogram')
const workPage = fs.readFileSync(path.join(root, 'pages/work/index.ts'), 'utf8')
const workTemplate = fs.readFileSync(path.join(root, 'pages/work/index.wxml'), 'utf8')
const kbPage = fs.readFileSync(path.join(root, 'pages/kb/index.ts'), 'utf8')

test('工作记录页不再提供手动生成监理日记入口', () => {
  assert.doesNotMatch(workTemplate, /openDiarySheet/)
  assert.doesNotMatch(workTemplate, /confirmDiary/)
  assert.doesNotMatch(workTemplate, /showDiarySheet/)
  assert.doesNotMatch(workPage, /generate-daily-diary/)
  assert.doesNotMatch(workPage, /openDiarySheet|confirmDiary|toggleDiaryPick/)
})

test('工作记录页仅保留昨日自动日记的只读查看', () => {
  assert.match(workTemplate, /昨日监理日记 · 自动生成/)
  assert.match(workTemplate, /bindtap="openDiaryDoc"/)
  assert.match(workPage, /yesterdayStr\(\)/)
  assert.match(workPage, /监理日记_\$\{yesterday\}/)
})

test('资料库历史入口仍在，但服务端已改为幂等返回', () => {
  assert.match(kbPage, /generate-daily-diary/)
})
