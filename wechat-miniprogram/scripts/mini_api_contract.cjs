const fs = require('fs')
const path = require('path')

const ROOT = path.resolve(__dirname, '..')
const MINI = path.join(ROOT, 'miniprogram')
const ROUTES_FILE = path.resolve(ROOT, '..', 'docs', 'backend-routes-2026-12-04.json')
const PREFIXES = [
  'agent', 'work-record', 'collaboration', 'document', 'documents', 'form-docs',
  'media', 'auth', 'hazard', 'project', 'signatures', 'signature', 'task',
  'ledger', 'kb', 'knowledge', 'inspection', 'acceptance-templates',
]

const raw = fs.readFileSync(ROUTES_FILE, 'utf8')
const jsonLine = raw.split(/\r?\n/).find((line) => line.trim().startsWith('['))
const routes = JSON.parse(jsonLine)

function walk(dir, out = []) {
  for (const name of fs.readdirSync(dir)) {
    const p = path.join(dir, name)
    const st = fs.statSync(p)
    if (st.isDirectory()) walk(p, out)
    else if (name.endsWith('.ts')) out.push(p)
  }
  return out
}

function normalize(p) {
  let value = p.replace(/\$\{[^}]*[Qq]uery[^}]*\}/g, '')
  value = value.split('?')[0].trim()
  value = value.replace(/\$\{[^}]+\}/g, '{param}')
  value = value.replace(/([^/])\{param\}/g, '$1/{param}')
  value = value.replace(/\/+$/, '')
  if (!value.startsWith('/api/')) value = '/api' + value
  return value
}

function matches(pattern, target) {
  const ps = pattern.split('/').filter(Boolean)
  const ts = target.split('/').filter(Boolean)
  for (let i = 0; i < ps.length; i += 1) {
    const seg = ps[i]
    if (seg.includes(':path')) return true
    if (i >= ts.length) return false
    if (seg.startsWith('{') && seg.endsWith('}')) continue
    if (seg !== ts[i]) return false
  }
  return ps.length === ts.length
}

const calls = new Map()
for (const file of walk(MINI)) {
  const text = fs.readFileSync(file, 'utf8')
  const regex = /['"`](\/(?:agent|work-record|collaboration|document|documents|form-docs|media|auth|hazard|project|signatures|signature|task|ledger|kb|knowledge|inspection|acceptance-templates)[^'"`\s]*)/g
  for (const match of text.matchAll(regex)) {
    const value = normalize(match[1])
    if (!calls.has(value)) calls.set(value, new Set())
    calls.get(value).add(path.relative(ROOT, file))
  }
}

const missing = []
const ok = []
const ignored = []
const dynamic = []
for (const [endpoint, files] of [...calls].sort()) {
  if (endpoint === '/api/document' || endpoint === '/api/work-record') {
    ignored.push({ endpoint, reason: 'base 前缀，实际拼接 /{id}', files: [...files].slice(0, 5) })
    continue
  }
  if (endpoint === '/api/task/{param}/{param}') {
    const actions = ['/respond', '/start', '/complete'].map((action) => ({
      action,
      ok: routes.some((route) => matches(route, `/api/task/{param}${action}`)),
    }))
    if (actions.every((item) => item.ok)) {
      dynamic.push({ endpoint, reason: '动态动作已校验', actions, files: [...files].slice(0, 5) })
    } else {
      missing.push({ endpoint, actions, files: [...files].slice(0, 5) })
    }
    continue
  }
  const matched = routes.some((route) => matches(route, endpoint))
  if (matched) ok.push(endpoint)
  else missing.push({ endpoint, files: [...files].slice(0, 5) })
}

const report = {
  at: new Date().toISOString(),
  routes: routes.length,
  endpoints: calls.size,
  okCount: ok.length,
  ignored,
  dynamic,
  missing,
}
fs.writeFileSync(path.resolve(ROOT, '..', 'docs', 'mini-api-contract-2026-12-04.json'), JSON.stringify(report, null, 2), 'utf8')
fs.writeFileSync(path.resolve(ROOT, '..', 'docs', 'mini-api-contract-2026-12-04.md'), [
  '# 小程序 API 路径契约',
  '',
  `- 后端路由：${routes.length}`,
  `- 小程序调用路径：${calls.size}`,
  `- 已验证：${ok.length}`,
  `- 忽略（base 前缀）：${ignored.length}`,
  `- 动态动作待人工：${dynamic.length}`,
  `- 未匹配：${missing.length}`,
  '',
  '| 小程序路径 | 文件 |',
  '|---|---|',
  ...missing.map((item) => `| ${item.endpoint} | ${item.files.join('<br>')} |`),
].join('\n'), 'utf8')
console.log(JSON.stringify(report, null, 2))
process.exit(missing.length ? 1 : 0)
