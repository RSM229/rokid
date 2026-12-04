/**
 * 小程序 Agent 入口棘轮：旧 /agent/chat 只允许出现在迁移清单内，新增即失败。
 * 用法：node scripts/mini_agent_endpoint_guard.cjs
 */
const fs = require('node:fs')
const path = require('node:path')

const ROOT = path.resolve(__dirname, '..')
const MINI = path.join(ROOT, 'wechat-miniprogram', 'miniprogram')
const ALLOWED_FUNCTIONS = new Set([
  'sendHandleAttachments',
  'runAgentWithMaterial',
  'submitAgentForm',
  'startAttachmentImport',
  'generateRecordFromFile',
  'handleLlmChat',
])

function walk(dir, out = []) {
  for (const name of fs.readdirSync(dir)) {
    const p = path.join(dir, name)
    const st = fs.statSync(p)
    if (st.isDirectory()) walk(p, out)
    else if (name.endsWith('.ts')) out.push(p)
  }
  return out
}

function enclosingFunction(lines, index) {
  for (let i = index; i >= 0 && index - i < 240; i -= 1) {
    const match = /^  (?:async\s+)?([A-Za-z_$][\w$]*)\s*\(/.exec(lines[i])
    if (match && !['if', 'for', 'while', 'switch', 'catch', 'function'].includes(match[1])) {
      return match[1]
    }
  }
  return '<unknown>'
}

const entries = []
for (const file of walk(MINI)) {
  const text = fs.readFileSync(file, 'utf8')
  const lines = text.split(/\r?\n/)
  lines.forEach((line, i) => {
    if (line.includes('AGENT_CHAT_ENDPOINT') || /['"`]\/agent\/chat/.test(line)) {
      if (/export const AGENT_CHAT_ENDPOINT/.test(line)) return
      if (/^\s*import\b/.test(line)) return
      entries.push({
        file: path.relative(ROOT, file),
        line: i + 1,
        fn: enclosingFunction(lines, i),
        text: line.trim(),
      })
    }
  })
}

const unexpected = entries.filter(item => !ALLOWED_FUNCTIONS.has(item.fn))
const report = {
  at: new Date().toISOString(),
  total: entries.length,
  allowed: entries.filter(item => ALLOWED_FUNCTIONS.has(item.fn)),
  unexpected,
}
fs.writeFileSync(path.join(ROOT, 'docs', 'mini-agent-endpoint-guard.json'),
  JSON.stringify(report, null, 2), 'utf8')
console.log(JSON.stringify(report, null, 2))
if (unexpected.length) {
  console.error('发现迁移清单外的新旧入口调用')
  process.exit(1)
}
