/**
 * 持续循环执行器：按路线逐条跑，跑完一轮再来一轮，直到出现 STOP 文件。
 * 用法：
 *   node loop.cjs                 # 无限循环
 *   MP_ROUNDS=3 node loop.cjs     # 只跑 3 轮
 *   MP_REPEAT=2 node loop.cjs     # 每条变体每轮跑 2 次
 * 停止：在本目录新建 STOP 文件（或运行 stop.bat）
 */
const fs = require('fs')
const path = require('path')
const automator = require('miniprogram-automator')
const { execFile } = require('child_process')
const ROUTES = require('./routes.cjs')

const CLI = process.env.MP_CLI || 'C:\\Program Files (x86)\\Tencent\\微信web开发者工具\\cli.bat'
const PROJECT = process.env.MP_PROJECT || 'D:\\xm\\rokid\\wechat-miniprogram'
const ROUNDS = Math.max(1, Number(process.env.MP_ROUNDS || 1)) // 默认跑一轮就停，修完再跑
const REPEAT = Math.max(1, Number(process.env.MP_REPEAT || 1))
const ONLY = (process.env.MP_ROUTE || '').split(',').map(s => s.trim()).filter(Boolean)
const RUN_ID = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
const OUT = path.join(__dirname, 'artifacts', `loop-${RUN_ID}`)
const LOG = path.join(OUT, 'loop.log')
const STOP = path.join(__dirname, 'STOP')

let mp, page, shotNo = 0
let blocked = false
const results = []
let round = 0

function log(line) {
  const text = `[${new Date().toLocaleTimeString('zh-CN')}] ${line}`
  console.log(text)
  fs.appendFileSync(LOG, text + '\n', 'utf-8')
}

function withTimeout(promise, ms, label) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`HARNESS_TIMEOUT ${label}`)), ms)
    promise.then(
      value => { clearTimeout(timer); resolve(value) },
      error => { clearTimeout(timer); reject(error) },
    )
  })
}

async function shot(name) {
  shotNo += 1
  const file = path.join(OUT, `${String(shotNo).padStart(3, '0')}-${name}.png`)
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
    if (target) { await target.it.tap(); await page.waitFor(600) }
    else { await (await page.$('.model-chip')).tap() }
  } catch { /* 保持默认 */ }
}

async function newChat() {
  let btn = null
  for (let i = 0; i < 2 && !btn; i += 1) {
    const left = await page.$('.nav-left')
    if (left) { await left.tap(); await page.waitFor(600) }
    btn = await page.$('.history-new')
  }
  if (btn) { await btn.tap(); await page.waitFor(1100) }
  await page.setData({ useEditor: false })
  await page.waitFor(400)
}

async function say(text, timeout = 180000) {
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

async function lastAssistant() {
  const d = await page.data()
  return [...(d.messages || [])].reverse().find(m => m.role === 'assistant') || null
}

async function confirmReviewPlan(timeout = 90000) {
  const started = Date.now()
  let clicked = false
  while (Date.now() - started < timeout) {
    const last = await lastAssistant()
    const plan = last?.reviewPlan
    if (plan && plan.status === 'executed') return last.text || '已建档'
    if (plan && !last.reviewCanConfirm) {
      const issues = last.reviewIssues || []
      throw new Error(`计划有待确认项：${issues[0] || '未知'}`)
    }
    if (plan && last.reviewCanConfirm && !clicked) {
      const buttons = await page.$$('.chat-generate-btn')
      if (buttons.length) {
        await buttons[buttons.length - 1].tap()
        clicked = true
        await page.waitFor(1200)
        continue
      }
    }
    await page.waitFor(1200)
  }
  throw new Error('等待执行计划超时')
}

async function checkHistory() {
  const left = await page.$('.nav-left')
  if (!left) throw new Error('找不到历史入口 .nav-left')
  await left.tap()
  await page.waitFor(900)
  const d = await page.data()
  if (!d.showHistory) throw new Error('历史面板未打开')
  const items = await page.$$('.history-item')
  if (!items.length) throw new Error('历史列表为空')
  await items[0].tap()
  await page.waitFor(1600)
  const after = await page.data()
  if ((after.messages || []).length < 2) throw new Error('历史恢复后消息不足')
}

async function runVariant(route, variant) {
  const record = { round, route: route.name, variant: variant.id, ok: false, reply: '', error: '', shot: '' }
  try {
    await newChat()
    let reply = await say(variant.text)
    if (variant.expectAnyBlocked) {
      const hit = variant.expect.some(w => reply.includes(w))
      const last = await lastAssistant()
      const blockedPlan = Boolean(last?.reviewPlan) && !last.reviewCanConfirm
      if (!hit && !blockedPlan) {
        throw new Error(`既未追问也未拦截：${reply.slice(0, 80)} plan=${Boolean(last?.reviewPlan)} canConfirm=${last?.reviewCanConfirm}`)
      }
      reply = `${reply}｜${blockedPlan ? '计划已拦截' : '已追问'}`
    } else if (variant.expectBlocked) {
      const last = await lastAssistant()
      if (!last?.reviewPlan) throw new Error('缺少 review_plan')
      if (last.reviewCanConfirm) {
        const digest = (last.reviewPlan.events || []).slice(0, 2).map(e => ({
          date: e.date,
          start: e.fields?.shijian_11_xunshi?.start_time || e.fields?.start_time || '',
          section: e.section,
        }))
        throw new Error(`缺关键字段却允许确认 ${JSON.stringify(digest)}`)
      }
      reply = `${last.text || ''}｜待确认：${(last.reviewIssues || [])[0] || ''}`.slice(0, 200)
    } else if (!variant.expect.some(w => reply.includes(w))) {
      throw new Error(`未命中 ${variant.expect.join('/')}：${reply.slice(0, 80)}`)
    }
    if (route.confirm === 'review' && variant.confirm !== false) {
      reply = await confirmReviewPlan()
      const last = await lastAssistant()
      if (last?.reviewPlan?.status !== 'executed') throw new Error('计划未执行')
      reply = `${reply}｜${last?.text || ''}`.slice(0, 200)
    } else if (route.confirm && variant.confirm !== false) {
      let after = await say(route.confirm)
      if (!/已记录|已生成|已创建/.test(after)) {
        after = await waitForAssistant(/已记录|已生成|已创建/, 30000) || after
      }
      if (!/已记录|已生成|已创建/.test(after)) throw new Error(`确认后未生成：${after.slice(0, 80)}`)
      reply = after
    }
    record.ok = true
    record.reply = reply.slice(0, 160)
    log(`✓ ${variant.id} 第${round}轮`)
  } catch (e) {
    record.error = e.message
    if (/Connection closed|getClients timeout|devTools is still running|not connected/i.test(e.message)) {
      record.blocked = true
      blocked = true
    }
    record.shot = blocked ? '' : await shot(`${variant.id}-r${round}-fail`)
    log(`✗ ${variant.id} 第${round}轮：${e.message}`)
  }
  results.push(record)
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
  const summary = Object.entries(byVariant).map(([id, s]) => {
    const rate = Math.round((s.pass / s.total) * 100)
    return `<tr class="${rate === 100 ? 'pass' : rate === 0 ? 'fail' : 'warn'}"><td>${id}</td><td>${s.pass}/${s.total}</td><td>${rate}%</td><td>${(s.errors[0] || '').replace(/</g, '&lt;')}</td></tr>`
  }).join('')
  const detail = results.slice(-200).reverse().map(r => `<tr class="${r.ok ? 'pass' : 'fail'}"><td>${r.round}</td><td>${r.route}</td><td>${r.variant}</td><td>${r.ok ? '通过' : '失败'}</td><td>${(r.error || r.reply).replace(/</g, '&lt;')}</td><td>${r.shot ? `<img src="${r.shot}">` : ''}</td></tr>`).join('')
  const html = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>持续测试 ${RUN_ID}</title>
<style>body{font-family:"Microsoft YaHei";background:#f4f6f9;padding:24px;color:#1f2937}.wrap{max-width:1100px;margin:auto}
h1{color:#123a6b;font-size:22px}.meta{color:#6b7280;font-size:13px;margin-bottom:16px}
table{width:100%;border-collapse:collapse;background:#fff;font-size:13px;margin-bottom:22px}
th,td{padding:8px 10px;border-bottom:1px solid #eef1f5;text-align:left;vertical-align:top}
th{background:#123a6b;color:#fff}tr.fail td{background:#fdecea}tr.pass td{background:#f3fbf6}tr.warn td{background:#fff8e6}
img{max-width:200px;border:1px solid #e5e9f0;border-radius:6px}</style></head><body><div class="wrap">
<h1>持续测试报告</h1><div class="meta">${RUN_ID}　轮次 ${round}　累计 ${total} 次，通过 ${pass}，通过率 ${Math.round(pass / Math.max(total, 1) * 100)}%</div>
<h2 style="font-size:16px;color:#123a6b">稳定性（按变体，累计）</h2>
<table><thead><tr><th>变体</th><th>通过</th><th>通过率</th><th>最近失败</th></tr></thead><tbody>${summary}</tbody></table>
<h2 style="font-size:16px;color:#123a6b">最近 200 条明细</h2>
<table><thead><tr><th>轮</th><th>路线</th><th>变体</th><th>结果</th><th>回复/错误</th><th>截图</th></tr></thead><tbody>${detail}</tbody></table>
</div></body></html>`
  fs.writeFileSync(path.join(OUT, 'report.html'), html, 'utf-8')
}

async function reconnect() {
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    log(`重连开发者工具（第 ${attempt} 次）…`)
    try { await mp.disconnect() } catch {}
    await new Promise(r => setTimeout(r, 15000))
    try {
      mp = await connect()
      await openAgent()
      await switchToCloudModel()
      blocked = false
      log('重连成功')
      return true
    } catch (e) {
      log(`重连失败：${e.message}`)
    }
  }
  return false
}

async function connect() {
  if (process.env.MP_WS) return automator.connect({ wsEndpoint: process.env.MP_WS })
  return automator.launch({ cliPath: CLI, projectPath: PROJECT, port: 9420 })
}

;(async () => {
  fs.mkdirSync(OUT, { recursive: true })
  if (fs.existsSync(STOP)) fs.unlinkSync(STOP)
  log(`开始：模式 ${ROUNDS ? ROUNDS + ' 轮' : '无限循环'}，每条变体 ${REPEAT} 次`)
  try {
    mp = await connect()
    await openAgent()
    await switchToCloudModel()
    const routes = ROUTES.filter(r => !ONLY.length || ONLY.includes(r.id))
    do {
      round += 1
      log(`—— 第 ${round} 轮 ——`)
      for (const route of routes) {
        for (const variant of route.variants) {
          if (fs.existsSync(STOP)) { log('检测到 STOP，结束'); return }
          for (let rep = 1; rep <= REPEAT; rep += 1) {
            if (fs.existsSync(STOP)) { log('检测到 STOP，结束'); return }
            if (blocked) break
            try {
              await withTimeout(runVariant(route, variant), 360000, `${variant.id}-r${round}`)
            } catch (e) {
              blocked = true
              results.push({ round, route: route.name, variant: variant.id, ok: false, reply: '', error: e.message, shot: '' })
              log(`✗ ${variant.id} 第${round}轮：${e.message}`)
            }
            if (!blocked) await page.waitFor(1500)
          }
          if (blocked) break
        }
        if (blocked) break
      }
      if (blocked) {
        if (!(await reconnect())) throw new Error('重连失败，停止循环')
        continue
      }
      try {
        await withTimeout(checkHistory(), 60000, 'history')
        results.push({ round, route: '历史恢复', variant: 'H1', ok: true, reply: '历史列表可打开并恢复', error: '', shot: '' })
        log('✓ H1 历史恢复')
      } catch (e) {
        results.push({ round, route: '历史恢复', variant: 'H1', ok: false, reply: '', error: e.message, shot: '' })
        log(`✗ H1 历史恢复：${e.message}`)
      }
      writeReport()
      execFile('D:/xm/rokid/cloud-backend/.venv/Scripts/python.exe', [path.join(__dirname, 'make_xlsx.py')], () => {})
      log(`第 ${round} 轮完成，报告已更新`)
    } while (!ROUNDS || round < ROUNDS)
  } catch (e) {
    log(`中断：${e.message}`)
    writeReport()
  } finally {
    writeReport()
    try { await mp.disconnect() } catch {}
    log('已停止')
  }
})()
