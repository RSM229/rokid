const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const root = path.join(__dirname, '../miniprogram')
const workPage = fs.readFileSync(path.join(root, 'pages/work/index.ts'), 'utf8')
const agentPage = fs.readFileSync(path.join(root, 'pages/agent/index.ts'), 'utf8')
const agentTemplate = fs.readFileSync(path.join(root, 'pages/agent/index.wxml'), 'utf8')

test('工作记录页不再手动生成监理日志', () => {
  assert.doesNotMatch(workPage, /generate-daily-log/)
  assert.match(workPage, /监理日志由系统每天自动生成/)
})

test('工作台对话/弹层不再调手动日志接口', () => {
  assert.doesNotMatch(agentPage, /generate-daily-log/)
  assert.match(agentPage, /先给每位有工作记录的成员生成个人日记/)
  assert.match(agentTemplate, /生成监理日志/)
})

test('监理日志说明为「自动汇总个人日记」而非手动生成', () => {
  assert.match(agentPage, /汇总成全项目一份日志/)
  assert.match(agentPage, /不需要手动生成/)
})
