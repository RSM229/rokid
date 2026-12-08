const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const root = path.join(__dirname, '../miniprogram')
const page = fs.readFileSync(path.join(root, 'pages/agent/index.ts'), 'utf8')
const template = fs.readFileSync(path.join(root, 'pages/agent/index.wxml'), 'utf8')
const service = fs.readFileSync(path.join(root, 'services/work-review.ts'), 'utf8')

test('草稿缺项不出拦截卡：只有可确认时才显示生成按钮', () => {
  // 2026-12-08 产品明确：缺项不再出卡片，由助手文字提醒；按钮只由 reviewCanConfirm 控制。
  assert.match(template, /item\.reviewCanConfirm/)
  assert.doesNotMatch(template, /chat-generate-blocked/)
  assert.doesNotMatch(template, /reviewIssues\[0\]/)
})

test('保存后再次检查服务端追加的阻断项，避免点击后才 403', () => {
  assert.match(page, /postSaveIssues = reviewIssues\(plan\)/)
  assert.match(page, /reviewCanConfirm: false/)
})

test('服务端 issues 会并入前端阻断项', () => {
  assert.match(service, /plan\.serverIssues \|\| \[\]/)
  assert.match(service, /Array\.isArray\(result\.issues\) \? result\.issues : \[\]/)
})
