const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const root = path.join(__dirname, '../miniprogram')
const page = fs.readFileSync(path.join(root, 'pages/agent/index.ts'), 'utf8')
const review = fs.readFileSync(path.join(root, 'services/work-review.ts'), 'utf8')

test('导入文件支持 xlsx/csv 并走附件句柄 + agent 按需读取', () => {
  assert.match(page, /extension: \['pdf', 'docx', 'doc', 'xlsx', 'csv', 'txt', 'md'\]/)
  assert.match(page, /uploadAttachment/)
  assert.match(page, /attachment_ids: attachmentIds/)
  assert.match(page, /attachment_read_table/)
  assert.match(page, /\/agent\/import-plan/)
})

test('长文本出现多个日期/类型时自动进入多条整理', () => {
  assert.match(page, /looksLikeMultiRecordText/)
  assert.match(page, /dates\.length >= 2 \|\| types\.length >= 2/)
  assert.match(page, /importTextAsRecords/)
})

test('审核卡复用现有 reviewPlan 渲染与确认链路', () => {
  assert.match(page, /reviewEvents: this\.inlineReviewEvents\(plan\)/)
  assert.match(page, /reviewCanConfirm: issues\.length === 0/)
  assert.match(review, /export function reviewPlanFromServer/)
})
