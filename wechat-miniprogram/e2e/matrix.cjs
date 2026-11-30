/**
 * 路线矩阵执行器：每条路线多种说法 × 多轮重复，统计稳定性。
 * 用法：
 *   MP_ROUTE=A,B node matrix.cjs          # 只跑指定路线
 *   MP_REPEAT=2 node matrix.cjs           # 每条变体重复次数
 */
const fs = require('fs')
const path = require('path')
const automator = require('miniprogram-automator')
const ROUTES = require('./routes.cjs')

const CLI = process.env.MP_CLI || 'C:\\Program Files (x86)\\Tencent\\微信web开发者工具\\cli.bat'
const PROJECT = process.env.MP_PROJECT || 'D:\\xm\\rokid\\wechat-miniprogram'
const REPEAT = Math.max(1, Number(process.env.MP_REPEAT || 2))
const ONLY = (process.env.MP_ROUTE || '').split(',').map(s => s.trim()).filter(Boolean)
const ONLY_V = (process.env.MP_VARIANT || '').split(',').map(s => s.trim()).filter(Boolean)
const RUN_ID = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
const OUT = path.join(__dirname, 'artifacts', RUN_ID)

let mp, page, shotNo = 0
const results = []

async function shot(name) {
  shotNo += 1
  const file = path.join(OUT, `${String(shotNo).padStart(2, '0')}-${name}.png`)
  try { await mp.screenshot({ path: file }); return path.relative(OUT, file) } catch { return '' }
}

async function openAgent() {
  page = await mp.reLaunch('/pages/agent/index')
  await page.waitFor(1800)
  if (!String(page.path || '').includes('pages/agent')) throw new Error('未登录或不在工作台')
  await page.setData({ useEditor: false })
  await page.waitFor(500)
}

async function switchToCloudModel() {
  try {
    await (await page.$('.model-chip')).tap()
    await page.waitFor(500)
    const items = await page.$$('.model-menu-item')
    const target = (await Promise.all(items.map(async it => ({ it, m: await it.attribute('data-model') }))))
      .find(x => x.m === 'deepseek-v4.1-flash-1017')
    if (!target) { await (await page.$('.model-chip')).tap(); return }
    await target.it.tap()
    await page.waitFor(600)
  } catch { /* 保持默认模型 */ }
}

async function newChat() {
  await (await page.$('.nav-left'))?.tap()
  await page.waitFor(600)
  let btn = await page.$('.history-new')
  if (!btn) {
    await (await page.$('.nav-left'))?.tap()
    await page.waitFor(600)
    btn = await page.$('.history-new')
  }
  if (btn) { await btn.tap(); await page.waitFor(1100) }
  await page.setData({ useEditor: false })
  await page.waitFor(400)
}

async function say(text, timeout = 150000) {
  const before = (await page.data()).messages.length
  await (await page.$('.chat-textarea')).input(text)
  await (await page.$('.send-fab')).tap()
  const started = Date.now()
  while (Date.now() - started < timeout) {
    await page.waitFor(900)
    const d = await page.data()
    if (!d.loading && d.messages.length > before) {
      const last = [...d.messages].reverse().find(m => m.role === 'assistant')
      const reply = String(last?.text || '')
      if (/额度已用尽|请充值/.test(reply)) throw new Error('模型额度不可用')
      return reply
    }
  }
  throw new Error('等待回复超时')
}


async function waitForAssistant(pattern, timeout = 30000) {
  const started = Date.now()
  while (Date.now() - started < timeout) {
    const d = await page.data()
    const last = [...d.messages].reverse().find(m => m.role === 'assistant')
    const text = String(last?.text || '')
    if (pattern.test(text)) return text
    await page.waitFor(1500)
  }
  return ''
}

async function runVariant(route, variant, rep) {
  const record = { route: route.name, variant: variant.id, rep, ok: false, reply: '', error: '', shot: '' }
  try {
    await newChat()
    let reply = await say(variant.text)
    const hit = variant.expect.some(w => reply.includes(w))
    if (!hit) throw new Error(`未命中 ${variant.expect.join('/')}：${reply.slice(0, 80)}`)
    if (route.confirm && variant.confirm !== false) {
      let after = await say(route.confirm)
      if (!/已记录|已生成|已创建/.test(after)) {
        after = await waitForAssistant(/已记录|已生成|已创建/, 30000) || after
      }
      if (!/已记录|已生成|已创建/.test(after)) throw new Error(`确认后未生成：${after.slice(0, 80)}`)
      reply = after
    }
    record.ok = true
    record.reply = reply.slice(0, 160)
  } catch (e) {
    record.error = e.message
    record.shot = await shot(`${variant.id}-r${rep}-fail`)
  }
  results.push(record)
  console.log(`${record.ok ? '✓' : '✗'} ${route.id}${variant.id} 第${rep}轮 ${record.ok ? '' : record.error}`)
}

function writeReport() {
  const total = results.length
  const pass = results.filter(r => r.ok).length
  const byVariant = {}
  for (const r of results) {
    byVariant[r.variant] = byVariant[r.variant] || { pass: 0, total: 0, errors: [] }
    byVariant[r.variant].total += 1
    if (r.ok) byVariant[r.variant].pass += 1
    else byVariant[r.variant].errors.push(r.error)
  }
  const rows = Object.entries(byVariant).map(([id, s]) => {
    const rate = Math.round((s.pass / s.total) * 100)
    return `<tr class="${rate === 100 ? 'pass' : rate === 0 ? 'fail' : 'warn'}"><td>${id}</td><td>${s.pass}/${s.total}</td><td>${rate}%</td><td>${s.errors[0] || ''}</td></tr>`
  }).join('')
  const detail = results.map(r => `<tr class="${r.ok ? 'pass' : 'fail'}"><td>${r.route}</td><td>${r.variant}</td><td>${r.rep}</td><td>${r.ok ? '通过' : '失败'}</td><td>${(r.error || r.reply).replace(/</g, '&lt;')}</td><td>${r.shot ? `<img src="${r.shot}">` : ''}</td></tr>`).join('')
  const html = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>路线矩阵 ${RUN_ID}</title>
<style>body{font-family:"Microsoft YaHei";background:#f4f6f9;padding:24px;color:#1f2937}.wrap{max-width:1100px;margin:auto}
h1{color:#123a6b;font-size:22px}.meta{color:#6b7280;font-size:13px;margin-bottom:16px}
table{width:100%;border-collapse:collapse;background:#fff;font-size:13px;margin-bottom:24px}
th,td{padding:8px 10px;border-bottom:1px solid #eef1f5;text-align:left;vertical-align:top}
th{background:#123a6b;color:#fff}tr.fail td{background:#fdecea}tr.pass td{background:#f3fbf6}tr.warn td{background:#fff8e6}
img{max-width:220px;border:1px solid #e5e9f0;border-radius:6px}</style></head><body><div class="wrap">
<h1>路线矩阵执行报告</h1><div class="meta">${RUN_ID}　共 ${total} 次，通过 ${pass} 次，通过率 ${Math.round(pass / total * 100)}%　每条变体重复 ${REPEAT} 轮</div>
<h2 style="font-size:16px;color:#123a6b">稳定性（按变体）</h2>
<table><thead><tr><th>变体</th><th>通过</th><th>通过率</th><th>失败原因</th></tr></thead><tbody>${rows}</tbody></table>
<h2 style="font-size:16px;color:#123a6b">明细</h2>
<table><thead><tr><th>路线</th><th>变体</th><th>轮次</th><th>结果</th><th>回复/错误</th><th>截图</th></tr></thead><tbody>${detail}</tbody></table>
</div></body></html>`
  fs.writeFileSync(path.join(OUT, 'report.html'), html, 'utf-8')
  return path.join(OUT, 'report.html')
}

;(async () => {
  fs.mkdirSync(OUT, { recursive: true })
  try {
    mp = process.env.MP_WS ? await automator.connect({ wsEndpoint: process.env.MP_WS })
      : await automator.launch({ cliPath: CLI, projectPath: PROJECT, port: 9420 })
    await openAgent()
    await switchToCloudModel()
    const routes = ROUTES.filter(r => !ONLY.length || ONLY.includes(r.id))
    for (const route of routes) {
      for (const variant of route.variants) {
        if (ONLY_V.length && !ONLY_V.includes(variant.id)) continue
        for (let rep = 1; rep <= REPEAT; rep += 1) {
          await runVariant(route, variant, rep)
        }
      }
    }
  } catch (e) {
    console.error('中断：', e.message)
  } finally {
    const report = writeReport()
    console.log('报告：', report)
    try { await mp.disconnect() } catch {}
  }
})()
