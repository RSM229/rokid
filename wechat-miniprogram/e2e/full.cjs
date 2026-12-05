/**
 * 小程序工作台完整页面测试（真实 UI / review_plan）。
 * 运行：
 *   cli auto --project D:\xm\rokid\wechat-miniprogram --auto-port 9420
 *   cd e2e
 *   $env:MP_WS="ws://127.0.0.1:9420"; node full.cjs
 */
const fs = require('fs')
const path = require('path')
const automator = require('miniprogram-automator')

const WS = process.env.MP_WS || 'ws://127.0.0.1:9420'
const RUN_ID = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
const OUT = path.join(__dirname, 'artifacts', `full-${RUN_ID}`)
const results = []
let mp, page, shotNo = 0

function log(line) {
  const text = `[${new Date().toLocaleTimeString('zh-CN')}] ${line}`
  console.log(text)
  fs.appendFileSync(path.join(OUT, 'full.log'), text + '\n', 'utf8')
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
  await page.waitFor(400)
}

async function newChat() {
  const left = await page.$('.nav-left')
  if (left) { await left.tap(); await page.waitFor(600) }
  const btn = await page.$('.history-new')
  if (btn) { await btn.tap(); await page.waitFor(1000) }
  await page.setData({ useEditor: false })
  await page.waitFor(400)
}

async function lastAssistant() {
  const d = await page.data()
  return [...(d.messages || [])].reverse().find(m => m.role === 'assistant') || null
}

async function say(text, timeout = 180000) {
  const before = (await page.data()).messages.length
  await (await page.$('.chat-textarea')).input(text)
  await page.waitFor(250)
  await (await page.$('.send-fab')).tap()
  const started = Date.now()
  while (Date.now() - started < timeout) {
    await page.waitFor(900)
    const d = await page.data()
    if (!d.loading && d.messages.length > before) {
      return String((await lastAssistant())?.text || '')
    }
  }
  throw new Error('等待回复超时')
}

async function confirmReview(timeout = 90000) {
  const started = Date.now()
  let clicked = false
  while (Date.now() - started < timeout) {
    const last = await lastAssistant()
    const plan = last?.reviewPlan
    if (plan && plan.status === 'executed') return
    if (plan && !last.reviewCanConfirm) throw new Error(`计划被拦：${(last.reviewIssues || [])[0] || ''}`)
    if (plan && last.reviewCanConfirm && !clicked) {
      const buttons = await page.$$('.chat-generate-btn')
      if (buttons.length) {
        await buttons[buttons.length - 1].tap()
        clicked = true
        await page.waitFor(1200)
        continue
      }
    }
    await page.waitFor(1000)
  }
  throw new Error('等待计划执行超时')
}

async function caseRun(name, fn) {
  if (process.env.MP_ONLY && !name.startsWith(process.env.MP_ONLY)) return
  const record = { name, ok: false, detail: '', shot: '' }
  try {
    await fn()
    record.ok = true
    record.detail = 'PASS'
    log(`✓ ${name}`)
  } catch (e) {
    record.detail = e.message
    log(`✗ ${name}：${e.message}`)
  }
  record.shot = await shot(name.replace(/[^\w\u4e00-\u9fa5-]+/g, '_'))
  results.push(record)
}

async function textRecord(name, text, expect = ['已整理', '候选']) {
  await newChat()
  const reply = await say(text)
  if (!expect.some(w => reply.includes(w))) throw new Error(`未命中 ${expect.join('/')}：${reply.slice(0, 80)}`)
  await confirmReview()
  const last = await lastAssistant()
  if (last?.reviewPlan?.status !== 'executed') throw new Error('计划未执行')
}

async function main() {
  fs.mkdirSync(OUT, { recursive: true })
  mp = await automator.connect({ wsEndpoint: WS })
  await openAgent()
  log('已连接工作台')

  await caseRun('01 首页/新建会话', async () => {
    await newChat()
    const d = await page.data()
    if (!(d.messages || []).length) throw new Error('消息为空')
    if ((d.messages || []).some(m => m.role === 'user')) throw new Error('新会话仍有用户消息')
    if (!(await page.$('.chat-textarea'))) throw new Error('缺少输入框')
  })

  await caseRun('02 知识问答', async () => {
    await newChat()
    const reply = await say('监理日志一般要写哪些内容？')
    if (reply.length < 10) throw new Error('回复过短')
  })

  await caseRun('03 巡视记录', async () => {
    await textRecord('巡视', '2026-11-27 16:41 日常巡视 内围排水沟，巡视人张三，没发现问题', ['已整理', '巡视'])
  })

  await caseRun('04 旁站记录', async () => {
    await textRecord('旁站', '2026-12-03 09:00-11:20 旁站基础垫层混凝土浇筑 dxw8-9段，8个工人，旁站人员张三，质检员、安全员、施工员均已到岗，施工单位中铁十二局，浇筑正常', ['已整理', '旁站'])
  })

  await caseRun('05 验收记录', async () => {
    await textRecord('验收', '2026-12-04 沙盛四路污水管道材料进场验收，验收内容：管材规格、外观、数量核对，检测报告 T-HNG-B-492-202500004；验收单位中铁十二局，监理验收人张三、施工单位质检员李四，自检合格，监理结论合格，规格 DRCP-Ⅲ 1000*2000mm，没有举牌验收照片，按无照片填写', ['已整理', '验收'])
  })

  await caseRun('06 见证记录', async () => {
    await textRecord('见证', '2026-12-04 见证取样 3号楼二层 钢筋 HRB400 Φ25 一组 送检，取样人张三，见证人李四，检测结果已出，见证结论合格', ['已整理', '见证'])
  })

  await caseRun('07 多记录', async () => {
    await textRecord('多记录', '整理两条巡视：2026-11-27 09:00 内围排水沟巡视人张三；2026-11-28 14:00 k10-360 过路支管巡视人李四；巡视内容：现场施工正常，未发现质量安全问题', ['已整理'])
    const last = await lastAssistant()
    const events = last?.reviewPlan?.events || []
    if (events.length < 2) throw new Error(`候选数 ${events.length}`)
  })

  await caseRun('08 缺时间被拦/追问', async () => {
    await newChat()
    const reply = await say('整理两条巡视：2026-11-27 上午内围排水沟巡视人张三；2026-11-28 下午 k10-360 过路支管巡视人李四；巡视内容：现场巡查，未见异常')
    const last = await lastAssistant()
    const blocked = last?.reviewPlan && !last.reviewCanConfirm
    if (!blocked && !/时间|几点/.test(reply)) throw new Error(`既未追问也未拦截：${reply.slice(0, 60)}`)
  })

  await caseRun('09 隐患提案', async () => {
    await newChat()
    const reply = await say('3#楼二层楼面有积水还有碎石，有滑倒风险，记一条隐患')
    const last = await lastAssistant()
    const candidates = last?.hazardCandidates || []
    if (!candidates.length && !/隐患/.test(reply)) throw new Error('未生成隐患候选')
    if (candidates.length) {
      const selectors = await page.$$('.inline-hazard-select')
      if (selectors.length) await selectors[0].tap()
      const confirm = await page.$('.inline-review-confirm')
      if (!confirm) throw new Error('缺少隐患确认按钮')
      await confirm.tap()
      await page.waitFor(2500)
      const after = await lastAssistant()
      if (!/已创建|已建档|隐患记录/.test(String(after?.hazardCandidateResult || ''))) {
        throw new Error('隐患未建档')
      }
    }
  })

  await caseRun('10 附件导入', async () => {
    await newChat()
    const filePath = await mp.evaluate(() => {
      const fs = wx.getFileSystemManager()
      const root = wx.env.USER_DATA_PATH
      const clear = (dir) => {
        let names = []
        try { names = fs.readdirSync(dir) } catch (e) { return }
        for (const name of names) {
          const p = `${dir}/${name}`
          try {
            const st = fs.statSync(p)
            if (st.isDirectory()) { clear(p); try { fs.rmdirSync(p) } catch (e) { /* ignore */ } }
            else fs.unlinkSync(p)
          } catch (e) { /* ignore */ }
        }
      }
      clear(root)
      const p = `${root}/e2e-probe.txt`
      fs.writeFileSync(p, '2026-12-04 沙盛四路 巡视 内围排水沟 巡视人张三 09:00-10:00 正常', 'utf8')
      return p
    })
    await page.setData({ attachments: [{ id: 'e2e', kind: 'file', path: filePath, name: 'e2e-probe.txt', ext: '.txt', size: 64 }], canSend: true, input: '这份文件请整理成一条巡视记录' })
    await page.waitFor(400)
    await (await page.$('.send-fab')).tap()
    await page.waitFor(3000)
    for (let i = 0; i < 60; i += 1) {
      const d = await page.data()
      if (!d.loading) break
      await page.waitFor(1000)
    }
    const last = await lastAssistant()
    if (!last?.reviewPlan && !/已整理/.test(String(last?.text || ''))) throw new Error('附件未生成计划')
    await confirmReview()
  })

  await caseRun('11 @资料库', async () => {
    await newChat()
    await page.setData({ showAtPanel: true })
    await page.waitFor(600)
    const search = await page.$('.at-search')
    if (!search) throw new Error('缺少 @ 搜索框')
    await search.input('巡视')
    await page.waitFor(1500)
    const items = await page.$$('.at-item')
    if (!items.length) throw new Error('@ 搜索无结果')
    await items[0].tap()
    await page.waitFor(500)
    const done = await page.$('.at-done-bar')
    if (done) await done.tap()
    await page.waitFor(500)
    const d = await page.data()
    if (!(d.mentions || []).length) throw new Error('未选中资料库引用')
    await page.setData({ showAtPanel: false })
    const reply = await say('按资料库内容说明巡视记录要求。')
    if (reply.length < 10) throw new Error('资料库回答过短')
  })

  await caseRun('12 停止生成', async () => {
    await newChat()
    await (await page.$('.chat-textarea')).input('请非常详细地解释监理日志、旁站记录、巡视记录、见证记录、平行检验、危大工程、起重机械、验收资料的全部填写要求，并逐条举例。')
    await page.waitFor(200)
    await (await page.$('.send-fab')).tap()
    await page.waitFor(600)
    const stop = await page.$('.send-fab.stop')
    if (!stop) throw new Error('未出现停止按钮')
    await stop.tap()
    await page.waitFor(1500)
    const text = String((await lastAssistant())?.text || '')
    if (!/已停止生成/.test(text)) throw new Error(`停止后回复：${text.slice(0, 60)}`)
  })

  await caseRun('13 历史恢复', async () => {
    const left = await page.$('.nav-left')
    if (!left) throw new Error('缺少历史入口')
    await left.tap()
    await page.waitFor(900)
    const d = await page.data()
    if (!d.showHistory) throw new Error('历史未打开')
    const items = await page.$$('.history-item')
    if (!items.length) throw new Error('历史为空')
    const list = d.historyList || []
    const index = list.findIndex(item =>
      Number(item.messageCount || 0) >= 2 || (item.messages || []).length >= 2)
    if (index < 0) throw new Error('没有可恢复的完整历史')
    await items[index].tap()
    let after = await page.data()
    for (let i = 0; i < 12 && (after.messages || []).length < 2; i += 1) {
      await page.waitFor(400)
      after = await page.data()
    }
    if ((after.messages || []).length < 2) {
      throw new Error(`历史恢复消息不足：index=${index} list=${JSON.stringify(list[index])} ` +
        `messages=${(after.messages || []).length}`)
    }
  })

  await caseRun('14 资料库页上传', async () => {
    const kbPage = await mp.reLaunch('/pages/kb/index')
    await kbPage.waitFor(2500)
    const d = await kbPage.data()
    if (!d.canUpload) throw new Error('当前资料库不可上传')
    const name = `e2e-kb-page-${Date.now()}.md`
    const filePath = await mp.evaluate((fileName) => {
      const fs = wx.getFileSystemManager()
      const root = wx.env.USER_DATA_PATH
      const clear = (dir) => {
        let names = []
        try { names = fs.readdirSync(dir) } catch (e) { return }
        for (const item of names) {
          const p = `${dir}/${item}`
          try {
            const st = fs.statSync(p)
            if (st.isDirectory()) { clear(p); try { fs.rmdirSync(p) } catch (e) { /* ignore */ } } else fs.unlinkSync(p)
          } catch (e) { /* ignore */ }
        }
      }
      clear(root)
      const p = `${root}/${fileName}`
      fs.writeFileSync(p, '# 页面上传测试\n\n2026-12-05 员工总结：安全巡检先描述现场事实，再给复查建议。', 'utf8')
      return p
    }, name)
    const result = await mp.evaluate((path, folder, fileName) => {
      const pages = getCurrentPages()
      const page = pages.find(item => item.route === 'pages/kb/index')
      if (!page) return 'no-page'
      return page.doUpload([{ path, name: fileName }], folder).then(() => 'ok').catch(e => String(e))
    }, filePath, d.currentFolderId || 0, name)
    if (result !== 'ok') throw new Error(`上传返回 ${result}`)
    await kbPage.waitFor(2500)
    const after = await kbPage.data()
    const names = (after.docs || []).map(item => item.filename)
    if (!names.includes(name)) throw new Error(`列表未见 ${name}`)
    await openAgent()
  })

  writeReport()
  await mp.disconnect()
  const pass = results.filter(r => r.ok).length
  log(`完成：${pass}/${results.length}`)
  process.exit(pass === results.length ? 0 : 1)
}

function writeReport() {
  const pass = results.filter(r => r.ok).length
  const rows = results.map(r => `<tr class="${r.ok ? 'pass' : 'fail'}"><td>${r.name}</td><td>${r.ok ? 'PASS' : 'FAIL'}</td><td>${(r.detail || '').replace(/</g, '&lt;')}</td><td>${r.shot ? `<img src="${r.shot}">` : ''}</td></tr>`).join('')
  const html = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>页面完整测试 ${RUN_ID}</title>
<style>body{font-family:"Microsoft YaHei";background:#f4f6f9;padding:24px;color:#1f2937}.wrap{max-width:1100px;margin:auto}h1{color:#123a6b}table{width:100%;border-collapse:collapse;background:#fff;font-size:13px}th,td{padding:8px;border-bottom:1px solid #eef1f5;vertical-align:top}th{background:#123a6b;color:#fff}tr.pass td{background:#f3fbf6}tr.fail td{background:#fdecea}img{max-width:220px;border:1px solid #e5e9f0}</style>
</head><body><div class="wrap"><h1>小程序工作台页面完整测试</h1><p>${RUN_ID}｜通过 ${pass}/${results.length}</p>
<table><thead><tr><th>用例</th><th>结果</th><th>说明</th><th>截图</th></tr></thead><tbody>${rows}</tbody></table></div></body></html>`
  fs.writeFileSync(path.join(OUT, 'report.html'), html, 'utf-8')
}

main().catch(async e => {
  try { if (mp) await mp.disconnect() } catch (_) {}
  console.log('SUITE FAIL', e.message)
  process.exit(1)
})
