/**
 * UI 测试：带水印验收照片 → 整理计划链（验收类型推断验证）
 *
 * 场景：用户发一张「检验批质量验收记录」公示牌照片 + 「记一条验收」
 * 期望：整理卡不再追问「验收类型」（水印里已印类型词）
 *
 * 环境适配同 agent-multiturn.test.cjs：每原子操作一条连接，evaluate 函数形式。
 * 图片：base64 经 evaluate 写入 wx.env.USER_DATA_PATH，再注入 Attachment 走
 * 真实 sendAttachments 链（上传→服务端 OCR→request-plan→review-plans）。
 *
 * 跑法：
 *   cli.bat auto --project <项目根> --auto-port 9420
 *   node tests/ui/agent-image-acceptance.test.cjs <图片绝对路径.png>
 */
const fs = require('fs')
const automator = require('miniprogram-automator')

const WS = 'ws://127.0.0.1:9420'
const IMG_PATH = process.argv[2] || 'D:/rokid/.workbuddy/tmp/acc_test_photo.png'
const sleep = ms => new Promise(r => setTimeout(r, ms))
function log(...a) { console.log('[ui]', ...a) }

async function atomic(label, fn, timeoutMs = 30000) {
  const mini = await automator.connect({ wsEndpoint: WS })
  try {
    return await Promise.race([
      fn(mini),
      new Promise((_, rej) => setTimeout(() => rej(new Error(label + ' timeout')), timeoutMs)),
    ])
  } finally {
    await mini.disconnect().catch(() => {})
  }
}

async function readState() {
  const raw = await atomic('read', m => m.evaluate(() => {
    const stack = getCurrentPages()
    const page = stack[stack.length - 1]
    if (!page) return JSON.stringify({ session: 0, msgs: [] })
    return JSON.stringify({
      session: page.currentSessionId,
      msgs: (page.data.messages || []).map(x => ({
        role: x.role,
        t: (x.text || x.reply || '').slice(0, 200),
        failed: !!x.failed,
        hasReviewPlan: !!x.reviewPlan,
        reviewPlanStatus: (x.reviewPlan || {}).status || '',
        reviewIssues: x.reviewIssues || [],
        reviewEvents: (x.reviewEvents || []).map(ev => ({
          recordType: ev.recordType || ev.record_type || '',
          missing: ev.missingFields || ev.missing_fields || ev.blockers || [],
        })),
        reviewProgress: x.reviewProgress || null,
      })),
    })
  }))
  return JSON.parse(raw || '{}')
}

async function main() {
  const imgBase64 = fs.readFileSync(IMG_PATH).toString('base64')
  log('image loaded:', IMG_PATH, Math.round(imgBase64.length / 1024) + 'KB(b64)')

  await atomic('reLaunch', m => m.evaluate(() => {
    wx.reLaunch({ url: '/pages/agent/index' })
    return 'OK'
  }))
  await sleep(3500)

  // ---- 0. 新建会话 ----
  const nc = await atomic('newChat', m => m.evaluate(() => {
    const stack = getCurrentPages()
    const page = stack[stack.length - 1]
    if (!page || typeof page.newChat !== 'function') return 'NO_NEWCHAT'
    page.newChat()
    return 'OK session=' + page.currentSessionId
  }))
  log('newChat:', nc)
  if (!String(nc).startsWith('OK')) throw new Error('newChat failed: ' + nc)
  await sleep(2500)

  // ---- 1. 写图片到模拟器文件系统 ----
  const writeFileResult = await atomic('writeFile', m => m.evaluate(b64 => {
    return new Promise(resolve => {
      const fsMgr = wx.getFileSystemManager()
      const filePath = `${wx.env.USER_DATA_PATH}/acc_test_photo.png`
      fsMgr.writeFile({
        filePath,
        data: b64,
        encoding: 'base64',
        success: () => resolve('WROTE ' + filePath),
        fail: err => resolve('FAIL ' + (err.errMsg || JSON.stringify(err))),
      })
    })
  }, imgBase64), 60000)
  log('writeFile:', String(writeFileResult).slice(0, 120))
  if (!String(writeFileResult).startsWith('WROTE')) {
    throw new Error('write image to USER_DATA_PATH failed: ' + writeFileResult)
  }
  const simulatorPath = String(writeFileResult).replace('WROTE ', '')

  // ---- 2. 注入 Attachment 并调真实 sendAttachments ----
  const sent = await atomic('sendAttachments', m => m.evaluate(path => {
    const stack = getCurrentPages()
    const page = stack[stack.length - 1]
    if (!page || typeof page.sendAttachments !== 'function') return 'NO_METHOD'
    const attachment = {
      id: 'ui-test-img-1',
      kind: 'image',
      path,
      name: 'acc_test_photo.png',
      ext: 'png',
      size: 84109,
    }
    // 走与真实交互一致的入口：塞输入区附件 + 文字，再触发 send
    page.setData({ attachments: [attachment], input: '记一条验收' })
    Promise.resolve(page.send()).catch(err => {
      console.error('[ui-test] send error', err)
    })
    return 'SENT'
  }, simulatorPath), 30000)
  log('sendAttachments driver:', sent)
  if (sent !== 'SENT') throw new Error('drive sendAttachments failed: ' + sent)

  // ---- 3. 等整理卡（上传 + OCR + VLM 观察 + request-plan + 保存，给足时间）----
  log('waiting review plan card (up to 100s) ...')
  let state = null
  let reviewMsg = null
  const deadline = Date.now() + 100000
  while (Date.now() < deadline) {
    await sleep(8000)
    state = await readState()
    const msgs = state.msgs || []
    const lastAsst = [...msgs].reverse().find(x => x.role === 'assistant')
    log('poll:', 'msgs=' + msgs.length, '| last assistant:', JSON.stringify((lastAsst || {}).t || '').slice(0, 90),
      '| hasReviewPlan=' + (lastAsst ? !!lastAsst.hasReviewPlan : false))
    if (lastAsst && lastAsst.hasReviewPlan) {
      reviewMsg = lastAsst
      break
    }
    if (lastAsst && /整理计划创建失败/.test(lastAsst.t || '')) {
      throw new Error('review plan creation failed: ' + lastAsst.t)
    }
  }
  if (!reviewMsg) throw new Error('no review plan card appeared in 100s')

  // ---- 4. 断言：验收类型 ----
  log('review card issues:', JSON.stringify(reviewMsg.reviewIssues))
  log('review events:', JSON.stringify(reviewMsg.reviewEvents))
  const flatIssues = (reviewMsg.reviewIssues || []).join(' ')
  const asksAcceptanceType = /验收类型/.test(flatIssues)
  log('')
  log('==== RESULT ====')
  log('issues contains 验收类型:', asksAcceptanceType)

  // 输出结论（供复现/修复两个阶段分别判断）
  console.log(asksAcceptanceType
    ? '\nREPRODUCED: 整理卡仍在追问「验收类型」——水印有类型词但未推断（生产未部署修复时的预期表现）'
    : '\nFIXED: 整理卡不再追问「验收类型」——水印推断已生效')
  process.exit(0)
}

main().catch(e => {
  console.error('[ui] FAILED:', e.message)
  process.exit(1)
})
setTimeout(() => { console.error('[ui] GLOBAL TIMEOUT 300s'); process.exit(2) }, 300000)
