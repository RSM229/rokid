/**
 * 监理通工作台 E2E 自动化（真机同款步骤）
 *
 * 作用：用微信开发者工具的自动化接口，像真人一样在小程序里输入、点发送、看回复，
 * 每个关键步骤截一张图，最后生成一份带截图的 report.html —— 能直接看到它做了什么。
 *
 * 运行前：
 *   1. 打开微信开发者工具，进入本项目，确认已登录（能看到工作台）。
 *   2. 设置 → 安全设置 → 打开「服务端口」。
 *   3. 在本目录执行：node runner.cjs
 *      或双击 run.bat。
 */
const fs = require('fs')
const path = require('path')
const automator = require('miniprogram-automator')

const CLI = process.env.MP_CLI || 'C:\\Program Files (x86)\\Tencent\\微信web开发者工具\\cli.bat'
const PROJECT = process.env.MP_PROJECT || 'D:\\xm\\rokid\\wechat-miniprogram'
const PORT = Number(process.env.MP_AUTO_PORT || 9420)
const RUN_ID = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
const OUT = path.join(__dirname, 'artifacts', RUN_ID)

const steps = []
let shotIndex = 0
let mp = null
let page = null

function log(entry) {
  steps.push({ at: new Date().toLocaleTimeString('zh-CN'), ...entry })
  const icon = entry.ok === false ? '✗' : entry.ok ? '✓' : '·'
  console.log(`${icon} [${entry.caseId || '-'}] ${entry.action}${entry.detail ? '：' + entry.detail : ''}`)
}

async function shot(name) {
  shotIndex += 1
  const file = path.join(OUT, `${String(shotIndex).padStart(2, '0')}-${name}.png`)
  try {
    await mp.screenshot({ path: file })
    const rel = path.relative(OUT, file)
    log({ action: '截图', detail: rel })
    return rel
  } catch (e) {
    return ''
  }
}

async function openAgent() {
  page = await mp.reLaunch('/pages/agent/index')
  await page.waitFor(1800)
  if (!String(page.path || '').includes('pages/agent')) {
    throw new Error('当前不在工作台页面（可能未登录）。请先在开发者工具里登录后再跑。')
  }
  // 富文本 editor 无法直接输入，切回 textarea 便于自动化
  await page.setData({ useEditor: false })
  await page.waitFor(600)
}

async function switchToCloudModel() {
  try {
    const chip = await page.$('.model-chip')
    if (!chip) return
    await chip.tap()
    await page.waitFor(500)
    const items = await page.$$('.model-menu-item')
    const target = (await Promise.all(items.map(async it => ({ it, m: await it.attribute('data-model') }))))
      .find(x => x.m === 'deepseek-v4.1-flash-1017')
    if (!target) { await chip.tap(); return }
    await target.it.tap()
    await page.waitFor(600)
    log({ action: '切换模型', detail: '云端 DS V4.1（deepseek-v4.1-flash-1017）', ok: true })
  } catch (e) {
    log({ action: '切换模型', detail: '跳过：' + e.message, ok: null })
  }
}

async function newChat() {
  try {
    const left = await page.$('.nav-left')
    if (left) { await left.tap(); await page.waitFor(700) }
    let btn = await page.$('.history-new')
    if (!btn) {
      await page.waitFor(600)
      const again = await page.$('.nav-left')
      if (again) { await again.tap(); await page.waitFor(700) }
      btn = await page.$('.history-new')
    }
    if (btn) {
      await btn.tap()
      await page.waitFor(1200)
      await page.setData({ useEditor: false })
      await page.waitFor(500)
      log({ action: '新建对话', detail: '已重置会话', ok: true })
    } else {
      log({ action: '新建对话', detail: '未找到「新建对话」按钮', ok: null })
    }
  } catch (e) {
    log({ action: '新建对话', detail: '跳过：' + e.message, ok: null })
  }
}

async function messages() {
  const data = await page.data()
  return Array.isArray(data.messages) ? data.messages : []
}

async function say(text, { timeout = 150000 } = {}) {
  const before = (await messages()).length
  const input = await page.$('.chat-textarea')
  if (!input) throw new Error('找不到输入框 .chat-textarea（页面结构可能已变化）')
  await input.input(text)
  await page.waitFor(300)
  const send = await page.$('.send-fab')
  if (!send) throw new Error('找不到发送按钮 .send-fab')
  await send.tap()
  log({ action: '发送消息', detail: text })

  const started = Date.now()
  while (Date.now() - started < timeout) {
    await page.waitFor(800)
    const data = await page.data()
    const list = Array.isArray(data.messages) ? data.messages : []
    if (!data.loading && list.length > before) {
      const last = [...list].reverse().find(item => item.role === 'assistant')
      const reply = String(last?.text || '')
      if (/额度已用尽|quota|余额不足|请充值/.test(reply)) {
        throw new Error(`模型额度不可用，自动化无法继续：${reply}`)
      }
      return { messages: list, reply }
    }
  }
  throw new Error(`等待回复超时（${Math.round(timeout / 1000)}s）：${text}`)
}

function expectContains(caseId, label, actual, expected) {
  const ok = expected.some(word => actual.includes(word))
  log({ caseId, action: label, detail: ok ? `命中「${expected.find(w => actual.includes(w))}」` : `未命中，实际：${actual.slice(0, 120)}`, ok })
  if (!ok) throw new Error(`${label}失败：期望包含 ${expected.join('/')}`)
}

function expectNotContains(caseId, label, actual, forbidden) {
  const hit = forbidden.find(word => actual.includes(word))
  log({ caseId, action: label, detail: hit ? `出现禁止内容「${hit}」` : '未出现禁止内容', ok: !hit })
  if (hit) throw new Error(`${label}失败：出现「${hit}」`)
}

async function caseRecordWorkEmpty() {
  const caseId = 'C1 空内容不建档'
  log({ caseId, action: '开始', detail: '输入「记录工作」' })
  const { reply } = await say('记录工作')
  const file = await shot('c1-reply')
  expectContains(caseId, '应追问现场内容', reply, ['部位', '现场', '内容', '哪个', '哪一类', '哪种', '类型'])
  expectNotContains(caseId, '不应生成空记录', reply, ['内容：工作', '未填写区域'])
  log({ caseId, action: '截图', detail: file })
}

async function caseInspectionAsk() {
  const caseId = 'C2 巡视追问部位'
  const { reply } = await say('记录日常巡视')
  await shot('c2-ask-part')
  expectContains(caseId, '应追问部位', reply, ['部位', '哪个'])
  expectNotContains(caseId, '不应先落一条空记录', reply, ['已记录'])
}

async function caseInspectionFill() {
  const caseId = 'C3 一句话补全'
  const { reply } = await say('2026/11/27 16:41 日常巡视 内围排水沟')
  await shot('c3-filled')
  expectContains(caseId, '应识别部位', reply, ['内围排水沟', '已识别'])
  expectContains(caseId, '应能继续', reply, ['确认', '生成', '还差', '已整理', '问题', '有没有'])
}

async function caseConfirm() {
  const caseId = 'C4 确认生成'
  const { reply } = await say('确认生成工作记录')
  await shot('c4-confirm')
  expectNotContains(caseId, '确认词不得并入草稿', reply, ['并入当前草稿'])
  expectContains(caseId, '应有生成/记录结果', reply, ['已生成', '已记录', '记录', '生成'])
}


async function casePangzhan() {
  const caseId = 'C6 旁站建档'
  const { reply } = await say('旁站 基础垫层混凝土浇筑 dxw8-9段 9:47到11:20 8个工人')
  await shot('c6-pangzhan')
  expectContains(caseId, '应识别为旁站', reply, ['旁站'])
  expectContains(caseId, '应接住部位/工序', reply, ['dxw8-9', '垫层', '混凝土'])
  const confirm = await say('结论符合要求，确认生成工作记录')
  await shot('c6-confirm')
  expectContains(caseId, '应生成记录', confirm.reply, ['已记录', '已生成', '已创建'])
}

async function caseYanshou() {
  const caseId = 'C7 验收建档'
  const { reply } = await say('雨水箱涵底板钢筋模板验收 DX-Y-8至DX-Y-9 合格')
  await shot('c7-yanshou')
  expectContains(caseId, '应识别为验收', reply, ['验收'])
  expectContains(caseId, '应接住结论', reply, ['合格'])
  const confirm = await say('确认生成工作记录')
  await shot('c7-confirm')
  expectContains(caseId, '应生成或有明确缺项', confirm.reply, ['已记录', '已生成', '照片', '还差'])
}

async function caseDocument() {
  const caseId = 'C8 生成监理日志'
  const { reply } = await say('生成今天的监理日志')
  await shot('c8-doc')
  expectContains(caseId, '应识别文书类型', reply, ['监理日志', '日志', '文书'])
  expectContains(caseId, '应有生成结果', reply, ['已生成', '已创建', '文书', '下载', '查看'])
}

async function caseWorkList() {
  const caseId = 'C5 工作记录可见'
  page = await mp.reLaunch('/pages/work/index')
  await page.waitFor(2000)
  await shot('c5-work-list')
  const data = await page.data()
  const list = data.records || data.list || data.items || []
  const ok = Array.isArray(list) ? list.length > 0 : true
  log({ caseId, action: '工作记录列表', detail: `条目 ${Array.isArray(list) ? list.length : '未知'}`, ok })
  if (!ok) throw new Error('工作记录列表为空')
}

function writeReport(error) {
  const pass = steps.filter(s => s.ok === true).length
  const fail = steps.filter(s => s.ok === false).length
  const rows = steps.map(s => `
    <tr class="${s.ok === false ? 'fail' : s.ok ? 'pass' : ''}">
      <td>${s.at}</td><td>${s.caseId || ''}</td><td>${s.action}</td>
      <td>${(s.detail || '').replace(/</g, '&lt;')}</td>
      <td>${s.ok === false ? '不通过' : s.ok ? '通过' : '—'}</td>
      <td>${s.detail && s.detail.endsWith('.png') ? `<img src="${s.detail}">` : ''}</td>
    </tr>`).join('')
  const html = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>工作台 E2E 报告 ${RUN_ID}</title>
<style>
body{font-family:"Microsoft YaHei",sans-serif;background:#f4f6f9;color:#1f2937;margin:0;padding:24px}
.wrap{max-width:1100px;margin:0 auto}
h1{font-size:22px;color:#123a6b;margin:0 0 6px}
.meta{color:#6b7280;font-size:13px;margin-bottom:18px}
.cards{display:flex;gap:12px;margin-bottom:18px}
.card{background:#fff;border-radius:12px;padding:14px 18px;border:1px solid #e5e9f0;min-width:120px}
.card b{display:block;font-size:22px;color:#123a6b}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:12px;overflow:hidden;font-size:13px}
th,td{padding:10px;border-bottom:1px solid #eef1f5;text-align:left;vertical-align:top}
th{background:#123a6b;color:#fff;font-weight:600}
tr.fail td{background:#fdecea}
tr.pass td{background:#f3fbf6}
img{max-width:260px;border:1px solid #e5e9f0;border-radius:8px}
.err{background:#fdecea;border:1px solid #f5c2c0;color:#b3261e;padding:12px 14px;border-radius:10px;margin-bottom:16px}
</style></head><body><div class="wrap">
<h1>工作台 E2E 自动化报告</h1>
<div class="meta">运行：${RUN_ID}　项目：${PROJECT}</div>
${error ? `<div class="err">执行中断：${String(error).replace(/</g, '&lt;')}</div>` : ''}
<div class="cards"><div class="card"><b>${steps.length}</b>步骤</div><div class="card"><b>${pass}</b>断言通过</div><div class="card"><b>${fail}</b>断言失败</div></div>
<table><thead><tr><th>时间</th><th>用例</th><th>动作</th><th>详情</th><th>结果</th><th>截图</th></tr></thead><tbody>${rows}</tbody></table>
</div></body></html>`
  fs.writeFileSync(path.join(OUT, 'report.html'), html, 'utf-8')
  return path.join(OUT, 'report.html')
}

;(async () => {
  fs.mkdirSync(OUT, { recursive: true })
  let error = null
  try {
    console.log('连接微信开发者工具…')
    if (process.env.MP_WS) {
      mp = await automator.connect({ wsEndpoint: process.env.MP_WS })
    } else {
      mp = await automator.launch({ cliPath: CLI, projectPath: PROJECT, port: PORT })
    }
    await openAgent()
    await shot('00-agent-home')
    await switchToCloudModel()
    await newChat()
    await caseRecordWorkEmpty()
    await newChat()
    await caseInspectionAsk()
    await caseInspectionFill()
    await caseConfirm()
    await newChat()
    await casePangzhan()
    await newChat()
    await caseYanshou()
    await newChat()
    await caseDocument()
    await caseWorkList()
  } catch (e) {
    error = e && e.message ? e.message : String(e)
    console.error('执行失败：', error)
    try { await shot('99-failure') } catch (_) {}
  } finally {
    const report = writeReport(error)
    console.log(`\n报告：${report}`)
    try { await mp.disconnect() } catch (_) {}
    process.exit(error ? 1 : 0)
  }
})()
