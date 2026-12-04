const fs = require('fs')
const path = require('path')

const ROOT = path.resolve(__dirname, '..')
const APP = path.join(ROOT, 'miniprogram')

function read(file) {
  return fs.readFileSync(path.join(APP, file), 'utf8')
}

const app = JSON.parse(read('app.json'))
const pages = app.pages || []
const missingFiles = []
for (const page of pages) {
  for (const ext of ['.json', '.ts', '.wxml']) {
    const file = path.join(APP, page + ext)
    if (!fs.existsSync(file)) missingFiles.push(page + ext)
  }
}

const handlerTargets = [
  ['pages/work/index.wxml', 'pages/work/index.ts'],
  ['pages/todo/index.wxml', 'pages/todo/index.ts'],
  ['pages/work/rectification.wxml', 'pages/work/rectification.ts'],
]
const handlerReports = []
for (const [wxml, ts] of handlerTargets) {
  const markup = read(wxml)
  const code = read(ts)
  const handlers = new Set()
  for (const match of markup.matchAll(/(?:bind|catch)(?:tap|input|change|submit|confirm|longpress)="([A-Za-z0-9_]+)"/g)) {
    handlers.add(match[1])
  }
  const missing = [...handlers].filter((name) => !new RegExp(`\\b${name}\\s*\\(`).test(code))
  handlerReports.push({ wxml, ts, handlers: [...handlers].sort(), missing })
}

const report = {
  at: new Date().toISOString(),
  pageCount: pages.length,
  missingFiles,
  handlerReports,
  ok: missingFiles.length === 0 && handlerReports.every((r) => r.missing.length === 0),
}
const outJson = path.resolve(ROOT, '..', 'docs', '页面契约检查-2026-12-04.json')
fs.writeFileSync(outJson, JSON.stringify(report, null, 2), 'utf8')
const md = [
  '# 小程序页面契约检查',
  '',
  `- 时间：${report.at}`,
  `- 页面数：${pages.length}`,
  `- 缺失文件：${missingFiles.length}`,
  `- 按钮 handler 缺失：${handlerReports.reduce((n, r) => n + r.missing.length, 0)}`,
  '',
  '| 页面 | handler 数 | 缺失 |',
  '|---|---|---|',
  ...handlerReports.map((r) => `| ${r.wxml} | ${r.handlers.length} | ${r.missing.join(', ') || '无'} |`),
]
fs.writeFileSync(path.resolve(ROOT, '..', 'docs', '页面契约检查-2026-12-04.md'), md.join('\n'), 'utf8')
console.log(JSON.stringify(report, null, 2))
process.exit(report.ok ? 0 : 1)
