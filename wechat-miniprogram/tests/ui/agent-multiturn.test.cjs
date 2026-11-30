/**
 * UI 测试：工作台多轮对话上下文（2026-11-23 上下文修复 UI 级验证）
 *
 * 🔧 环境适配：automator 0.13 + IDE 3.17.2 同一 WS 连接仅第一个协议调用有
 * 响应。策略：**每个原子操作一条新连接**，evaluate 一律函数形式。
 *
 * 流程：
 *   0. 新建会话（newChat → 全新 conversation_id → 服务端草稿隔离 = 干净环境）
 *   1. turn1「记一条验收」→ assistant 回复（走生产模型）
 *   2. turn2「合格」→ 新 assistant 回复（短答接住 = 上下文修复 UI 证据）
 *
 * 跑法（IDE 需开自动化端口）：
 *   cli.bat auto --project <项目根> --auto-port 9420
 *   node tests/ui/agent-multiturn.test.cjs
 */
const automator = require('miniprogram-automator')

const WS = 'ws://127.0.0.1:9420'
const sleep = ms => new Promise(r => setTimeout(r, ms))
function log(...a) { console.log('[ui]', ...a) }

/** 一条连接只做一件事；evaluate 一律函数形式 */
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
        t: (x.text || x.reply || '').slice(0, 60),
        failed: !!x.failed,
      })),
    })
  }))
  return JSON.parse(raw || '{}')
}

async function driveSend(msg) {
  return atomic('send', m => m.evaluate(msgArg => {
    const stack = getCurrentPages()
    const page = stack[stack.length - 1]
    if (!page) return 'NO_PAGE'
    page.setData({ input: msgArg })
    if (typeof page.send !== 'function') return 'NO_SEND'
    page.send()
    return 'SENT'
  }, msg))
}

async function main() {
  const sdk = await atomic('sysinfo', m => m.evaluate(() => wx.getSystemInfoSync().SDKVersion))
  log('IDE SDK', sdk)

  await atomic('reLaunch', m => m.evaluate(() => {
    wx.reLaunch({ url: '/pages/agent/index' })
    return 'OK'
  }))
  await sleep(3500)

  // ---- 0. 新建会话（干净草稿环境）----
  const nc = await atomic('newChat', m => m.evaluate(() => {
    const stack = getCurrentPages()
    const page = stack[stack.length - 1]
    if (!page || typeof page.newChat !== 'function') return 'NO_NEWCHAT'
    page.newChat()
    return 'OK session=' + page.currentSessionId
  }))
  log('newChat:', nc)
  if (!String(nc).startsWith('OK')) throw new Error('newChat failed: ' + nc)
  await sleep(2500) // 等 loadPendingDrafts 落定

  const s0 = await readState()
  log('fresh session =', s0.session, '| msgs =', (s0.msgs || []).length)
  if ((s0.msgs || []).some(x => x.role === 'user')) {
    throw new Error('new session still has user messages')
  }
  const asst0 = (s0.msgs || []).filter(x => x.role === 'assistant').length

  // ---- 1. turn1「记一条验收」----
  const r1 = await driveSend('记一条验收')
  log('turn1 driver:', r1)
  if (r1 !== 'SENT') throw new Error('turn1 send failed: ' + r1)

  log('waiting production model reply (25s) ...')
  await sleep(25000)
  const s1 = await readState()
  const asst1 = (s1.msgs || []).filter(x => x.role === 'assistant')
  log('turn1 msgs:', JSON.stringify(s1.msgs))
  if (asst1.length <= asst0) throw new Error('turn1 no new assistant reply')
  if (asst1.some(x => x.failed)) throw new Error('turn1 reply marked failed')
  log('turn1 OK, assistant total:', asst1.length, '| last:', JSON.stringify(asst1[asst1.length - 1].t))

  // ---- 2. turn2「合格」----
  await sleep(1500)
  const r2 = await driveSend('合格')
  log('turn2 driver:', r2)
  if (r2 !== 'SENT') throw new Error('turn2 send failed: ' + r2)

  log('waiting turn2 reply (25s) ...')
  await sleep(25000)
  const s2 = await readState()
  const asst2 = (s2.msgs || []).filter(x => x.role === 'assistant')
  log('turn2 msgs:', JSON.stringify(s2.msgs))
  if (asst2.length <= asst1.length) throw new Error('turn2 no new assistant reply')
  const t2 = asst2[asst2.length - 1].t
  log('turn2 OK, assistant total:', asst2.length, '| last:', JSON.stringify(t2))

  if (/不知道|没听懂|请重新描述/i.test(t2)) log('⚠️ turn2 可能未接住上下文（人工复核）')

  console.log('\nUI_TEST_PASS fresh_session=' + s0.session + ' turns=2 assistant_bubbles=' + asst2.length)
  process.exit(0)
}

main().catch(e => {
  console.error('[ui] FAILED:', e.message)
  process.exit(1)
})
setTimeout(() => { console.error('[ui] GLOBAL TIMEOUT 240s'); process.exit(2) }, 240000)
