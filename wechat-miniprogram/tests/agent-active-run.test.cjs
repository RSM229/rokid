const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const page = fs.readFileSync(
  path.join(__dirname, '../miniprogram/pages/agent/index.ts'),
  'utf8',
)

test('active-run is fetched from the conversation endpoint', () => {
  assert.match(page, /refreshActiveRun\(/)
  assert.match(page, /\/agent\/conversations\/\$\{encodeURIComponent\(cid\)\}\/active-run/)
  assert.match(page, /refreshActiveRun\(detail\.conversation_id\)/)
  assert.match(page, /onShow[\s\S]*refreshActiveRun/)
})

test('stopGeneration cancels server run before aborting local request', () => {
  assert.match(page, /async stopGeneration\(\)/)
  assert.match(page, /cancelAgentRequest\(requestId\)/)
  assert.match(page, /\/agent\/requests\/\$\{encodeURIComponent\(requestId\)\}\/cancel/)
})

test('attachment send issues the runtime request even after switching conversation', () => {
  assert.match(page, /请求必须始终发出/)
  assert.match(page, /const result = await request<AgentChatResponse>\(AGENT_RUNTIME_CHAT_ENDPOINT/)
  assert.doesNotMatch(
    page,
    /if \(!this\.isActiveConversation\(conversationId\)\) return\s*\n\s*\/\/ 用户消息气泡换成盖章成图/,
  )
})
