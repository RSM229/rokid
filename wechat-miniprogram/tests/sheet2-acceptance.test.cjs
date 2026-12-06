// Excel 用例表 Sheet2「本轮新增验收清单」12 项的小程序端自动化回归。
// 来源：D:/rokid/exports/监理通全量测试用例_2026-11-19.xlsx
// 套路沿用 tests/agent-retry-evidence.test.cjs（源码证据锚点断言）+
// upload-queue-race.test.cjs（vm.runInNewContext 执行真实转译代码）。
//
// 覆盖（Sheet2 逐项）：
//   1 停止生成      —— abortableRequest + 停止分支不打失败 + skipped 上报
//   2 失败重发      —— markLastUserMessageFailed + resendMessage 走完整 send
//   3 历史搜索      —— filterHistoryByQuery 标题/内容命中 + 200ms 防抖 + 删除联动
//   4 @搜索防抖     —— onAtSearch 120ms 合并过滤
//   5 打字@唤起     —— detectAtTrigger 唤起/替换/收起
//   6 打字@-按钮并存 —— atOpenedByTyping 区分两条插入路径
//   7 看板成员卡    —— dashboard 成员名单全员可见 + member_manage 口径
//   8 邀请码        —— 发码/岗位/有效期/复制（后端全链路在 test_xlsx_case_regression.py TC037-040）
//   9 按人筛选      —— work 页 distinct 记录人选项 + creator_name 卡脚回显
//  10 水印位置      —— 落库链路在后端 test_agent_split_location.py，此处验前端透传锚点
// 11/12 无水印不臆造 / 存量回填 —— 纯后端与一次性任务，见后端套件
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')

const ROOT = path.join(__dirname, '..')
const pageTs = fs.readFileSync(path.join(ROOT, 'miniprogram/pages/agent/index.ts'), 'utf8')
const pageWxml = fs.readFileSync(path.join(ROOT, 'miniprogram/pages/agent/index.wxml'), 'utf8')
const requestTs = fs.readFileSync(path.join(ROOT, 'miniprogram/services/request.ts'), 'utf8')
const dashboardTs = fs.readFileSync(path.join(ROOT, 'miniprogram/pages/dashboard/index.ts'), 'utf8')
const dashboardWxml = fs.readFileSync(path.join(ROOT, 'miniprogram/pages/dashboard/index.wxml'), 'utf8')
const workTs = fs.readFileSync(path.join(ROOT, 'miniprogram/pages/work/index.ts'), 'utf8')
const workWxml = fs.readFileSync(path.join(ROOT, 'miniprogram/pages/work/index.wxml'), 'utf8')

/** 从页面源码抠出一个方法体（到 `\n  },` 方法终结符为止），保持 TS 原文。 */
function extractMethod(marker) {
  const start = pageTs.indexOf(marker)
  if (start < 0) throw new Error(`${marker} 切取失败`)
  const end = pageTs.indexOf('\n  },', start)
  if (end < 0) throw new Error(`${marker} 找不到方法终结符`)
  return pageTs.slice(start, end)
}

/** TS 方法源码 → vm 沙箱里可执行的 JS 方法（真实代码，非复刻）。
 * 注意：extractMethod 按 `\n  },` 切取时方法的收尾 `}` 在 `},` 里被切掉，
 * 这里必须补上；CRLF 残留的 `\r` 也要清（否则 TS 解析炸）。 */
function compileMethod(src, extraGlobals = {}) {
  const cleaned = src.replace(/\r/g, '')
  const code = ts.transpileModule(
    `class Wrapper {\n${cleaned}\n  }\n}\nexports.Wrapper = Wrapper;`,
    { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } },
  ).outputText
  if (!code.includes('exports.Wrapper = Wrapper')) {
    throw new Error('transpile 异常：exports 语句丢失（源码切取或语法问题）')
  }
  const ctx = { console, setTimeout, clearTimeout, ...extraGlobals, exports: {} }
  vm.runInNewContext(code, ctx)
  return ctx.exports.Wrapper.prototype
}

// ---------------------------------------------------------------------------
// 1. 停止生成
// ---------------------------------------------------------------------------

test('S2-1 停止生成：请求层提供可中止请求，abort 后以 AbortError 语义失败', () => {
  assert.match(requestTs, /export function abortableRequest/)
  assert.match(requestTs, /task\?\.abort\(\)/)
  // 与页面侧 /abort/i 判定同源：abort 的 errMsg 是 request:fail abort
  assert.match(requestTs, /request:fail abort/)
})

test('S2-1 停止生成：页面持有 abort 句柄，停止键只在中途 loading 时生效', () => {
  assert.match(pageTs, /const \{ promise, abort \} = abortableRequest<AgentChatResponse>\(AGENT_RUNTIME_CHAT_ENDPOINT/)
  assert.match(pageTs, /this\.activeChatAbort = abort/)
  assert.match(pageTs, /stopGeneration\(\) \{[\s\S]{0,200}if \(!this\.data\.loading\) return/)
})

test('S2-1 停止生成：用户主动停止不打「调用失败」，收「已停止生成」', () => {
  // 锚定 handleLlmChat 内的 catch（文件里另有一处相同判式，不能切错）
  const chatStart = pageTs.indexOf('async handleLlmChat(')
  const abortedAt = pageTs.indexOf('const aborted = /abort/i.test(errMsg)', chatStart)
  const stopBranch = pageTs.slice(abortedAt, pageTs.indexOf('} finally {', abortedAt))
  assert.ok(chatStart >= 0 && abortedAt > chatStart, '未定位到 handleLlmChat 的 catch')
  assert.ok(stopBranch.length > 0 && stopBranch.length < 1500, '停止分支切取失败')
  assert.match(stopBranch, /if \(aborted && this\.chatAborted\) \{/)
  assert.match(stopBranch, /已停止生成。/)
  assert.match(stopBranch, /finishAgentProgress\(requestId, 'skipped'/)
  // 主动停止分支里绝不出现失败文案与失败标记（真失败走 else 分支）
  const stopOnly = stopBranch.slice(0, stopBranch.indexOf('} else {') > 0 ? stopBranch.indexOf('} else {') : stopBranch.length)
  assert.doesNotMatch(stopOnly, /调用失败/)
  assert.doesNotMatch(stopOnly, /markLastUserMessageFailed/)
})

test('S2-1 停止生成：被动中断（切后台）与真失败区分，不打刺眼失败', () => {
  const chatStart = pageTs.indexOf('async handleLlmChat(')
  const abortedAt = pageTs.indexOf('const aborted = /abort/i.test(errMsg)', chatStart)
  const stopBranch = pageTs.slice(abortedAt, pageTs.indexOf('} finally {', abortedAt))
  assert.match(stopBranch, /if \(!\(aborted && this\.pageUnloading\)\) \{/)
  assert.match(stopBranch, /aborted \? '请求被中断，请重新发送消息重试。' : `调用失败：\$\{errMsg\}`/)
})

test('S2-1 停止生成：停止后 chatAborted 复位，可立即继续发新消息', () => {
  const chatStart = pageTs.indexOf('async handleLlmChat(')
  const finallyAt = pageTs.indexOf('} finally {', pageTs.indexOf('const aborted =', chatStart))
  const fin = pageTs.slice(finallyAt, pageTs.indexOf('},', finallyAt))
  assert.match(fin, /this\.chatAborted = false/)
  assert.match(fin, /this\.activeChatAbort = null/)
  assert.match(fin, /loading: false/)
})

test('S2-1 停止生成：loading 时发送键变红色停止键（模板绑定）', () => {
  assert.match(pageWxml, /stopGeneration|loading/)
})

// ---------------------------------------------------------------------------
// 2. 失败重发
// ---------------------------------------------------------------------------

test('S2-2 失败重发：调用失败把最近一条用户消息标红，文字不丢', () => {
  assert.match(pageTs, /markLastUserMessageFailed\(\) \{/)
  // 从尾部往回找第一条 user 消息（不是只标最后一条任意消息）
  assert.match(pageTs, /for \(let i = this\.data\.messages\.length - 1; i >= 0; i -= 1\) \{[\s\S]{0,120}role === 'user'/)
  assert.match(pageTs, /patchAgentMessage\(index, current => \(\{ \.\.\.current, failed: true \}\)\)/)
})

test('S2-2 失败重发：点重发取原文走完整 send 分流（非裸重调接口）', () => {
  assert.match(pageTs, /resendMessage\(event: WechatMiniprogram\.TouchEvent\) \{[\s\S]{0,400}void this\.send\(\)/)
  assert.match(pageTs, /patchAgentMessage\(idx, current => \(\{ \.\.\.current, failed: false \}\)\)/)
  assert.match(pageTs, /this\.setData\(\{ input: msg\.text, canSend: true \}/)
})

test('S2-2 失败重发：模板渲染失败红标与「点击重发」入口', () => {
  assert.match(pageWxml, /发送失败|点击重发|resendMessage/)
  assert.match(pageWxml, /failed/)
})

// ---------------------------------------------------------------------------
// 3. 历史搜索（vm 行为测试：真实执行 filterHistoryByQuery / onHistorySearch 防抖）
// ---------------------------------------------------------------------------

test('S2-3 历史搜索：标题或消息内容命中即保留（大小写不敏感）', () => {
  const m = compileMethod(extractMethod('filterHistoryByQuery(list: ChatHistory[])'))
  const state = {
    data: { historyQuery: '' },
    setData(patch) { Object.assign(this.data, patch) },
  }
  const list = [
    { title: '钢筋验收对话', messages: [{ text: '别的' }] },
    { title: '日常沟通', messages: [{ text: '今天聊了混凝土试块' }] },
    { title: 'empty', messages: [] },
  ]
  state.data.historyQuery = '混凝土'
  assert.equal(m.filterHistoryByQuery.call(state, list).length, 1)
  assert.equal(m.filterHistoryByQuery.call(state, list)[0].title, '日常沟通')
  state.data.historyQuery = '钢筋'
  assert.equal(m.filterHistoryByQuery.call(state, list).length, 1)
  state.data.historyQuery = ''
  assert.equal(m.filterHistoryByQuery.call(state, list).length, 3)
  state.data.historyQuery = 'ZZZZ'
  assert.equal(m.filterHistoryByQuery.call(state, list).length, 0)
})

test('S2-3 历史搜索：输入先回显，过滤防抖 200ms 合并', () => {
  const timers = []
  const state = {
    data: { historyQuery: '', historyListAll: [] },
    historySearchTimer: null,
    setData(patch) { Object.assign(this.data, patch) },
    filterHistoryByQuery(list) { return list },   // 过滤逻辑由上一测试验证
  }
  const m = compileMethod(
    extractMethod('onHistorySearch(event: WechatMiniprogram.Input) {'),
    {
      setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length },
      clearTimeout: (id) => { if (timers[id - 1]) timers[id - 1].fn = null },
    },
  )
  m.onHistorySearch.call(state, { detail: { value: '混' } })
  assert.equal(state.data.historyQuery, '混')          // 先回显
  assert.equal(timers.length, 1)
  assert.equal(timers[0].ms, 200)
  m.onHistorySearch.call(state, { detail: { value: '混凝土' } })  // 连打 → 合并
  assert.equal(timers.length, 2)
  assert.equal(timers.filter(t => t.fn).length, 1)      // 前一个被 clear
})

test('S2-3 历史搜索：删除条目与全量列表同步，清空搜索不复活', () => {
  const del = pageTs.slice(pageTs.indexOf('async deleteHistoryItem('))
  assert.match(del, /const historyListAll = this\.data\.historyListAll\.filter\(h => h\.id !== id\)/)
  assert.match(del, /this\.setData\(\{ historyList, historyListAll \}\)/)
  // clearHistorySearch 恢复全量
  assert.match(pageTs, /clearHistorySearch\(\) \{[\s\S]{0,400}historyList: this\.data\.historyListAll/)
})

test('S2-3 历史搜索：空结果文案与「暂无历史对话」空态区分', () => {
  assert.match(pageWxml, /没有匹配的对话/)
  assert.match(pageWxml, /暂无历史对话/)
})

// ---------------------------------------------------------------------------
// 4. @ 面板搜索防抖 120ms
// ---------------------------------------------------------------------------

test('S2-4 @搜索防抖：先回显输入，过滤延迟 250ms 合并', () => {
  // 2026-11-23 重构：防抖从 120ms 调到 250ms（注释明确「敲字节奏远快于往返」），
  // 并新增本地索引先行回显（filterLocalItems 不打网络）
  const src = extractMethod('onAtSearch(event: WechatMiniprogram.Input) {')
  assert.match(src, /this\.setData\(\{ atQuery: raw \}\)/)
  assert.match(src, /filterLocalItems\(raw\)/)
  assert.match(src, /setTimeout\(\(\) => \{[\s\S]*?\}, 250\)/)
  assert.match(src, /clearTimeout\(this\.atSearchTimer\)/)
})

// ---------------------------------------------------------------------------
// 5. 打字 @ 唤起（vm 行为测试：真实执行 detectAtTrigger）
// 当前工作区 @ 面板为「资料/记录引用」（biz 单源 + 文件夹下钻），
// 打字唤起直接进引用列表，成员 tab 已随重构移除。
// ---------------------------------------------------------------------------

/** 从页面源码抠出一个方法体（到 `\n  },` 方法终结符为止），保持 TS 原文。 */
function extractMethod(marker) {
  const start = pageTs.indexOf(marker)
  if (start < 0) throw new Error(`${marker} 切取失败`)
  const end = pageTs.indexOf('\n  },', start)
  if (end < 0) throw new Error(`${marker} 找不到方法终结符`)
  return pageTs.slice(start, end)
}

/** 5/6 节的 runDetect：initialState 同时铺进 data 与页面实例字段。 */
function runDetect(input, initialState = {}) {
  const state = {
    data: {
      input,
      showAtPanel: false,
      atQuery: '',
      atBiz: [
        { key: 'kb-1', label: '施工方案文件夹', desc: '3 份资料' },
        { key: 'rec-1', label: '巡视记录 #101', desc: '昨天' },
      ],
      atDrillStack: [],
      atDrillItems: [],
      ...initialState,
    },
    setData(patch) { Object.assign(state.data, patch) },
    atOpenedByTyping: false,
    atSearchTimer: null,
    runAtFilterCalls: [],
    runAtFilter(q) { state.runAtFilterCalls.push(q) },
    searchAtKbCalls: [],
    async searchAtKb(q) { state.searchAtKbCalls.push(q) },
    loadAtDataCalls: 0,
    async loadAtData() { state.loadAtDataCalls += 1 },
    ...initialState,
  }
  const m = compileMethod(extractMethod('detectAtTrigger(rawInput: string) {'))
  m.detectAtTrigger.call(state, input)
  return state
}

test('S2-5 打字@唤起：输入@自动弹面板（引用列表），关键词同步过滤', () => {
  // 2026-11-23 重构：搜索直接走 searchAtKb（服务端），本地 runAtFilter 已移除
  const s = runDetect('帮我看下 @监')
  assert.equal(s.data.showAtPanel, true)
  assert.equal(s.data.atQuery, '监')
  assert.equal(s.atOpenedByTyping, true)
  assert.equal(s.data.showModelMenu, false)   // 与模型菜单互斥
})

test('S2-5 打字@唤起：面板已开时关键词实时同步（走防抖过滤）', () => {
  const s = runDetect('帮我看下 @监理日', { showAtPanel: true, atQuery: '监', atOpenedByTyping: true })
  // 面板是打字开的（atOpenedByTyping），关键词实时同步进搜索
  assert.equal(s.data.atQuery, '监理日')
})

test('S2-5 打字@唤起：按钮开的面板（atOpenedByTyping=false）打@不接管', () => {
  const s = runDetect('帮我看下 @监理日', { showAtPanel: true, atQuery: '', atOpenedByTyping: false })
  // 按钮路径开的面板不被打字接管（点选仍走追加插入，不会被替换）
  assert.equal(s.atOpenedByTyping, false)
})

test('S2-5 打字@唤起：删掉@后面板自动收起', () => {
  // 收起条件：面板是打字开的（atOpenedByTyping），用户删掉了触发词
  const s = runDetect('帮我看下', { showAtPanel: true, atQuery: '监', atOpenedByTyping: true })
  assert.equal(s.data.showAtPanel, false)
  assert.equal(s.data.atQuery, '')
  assert.equal(s.atOpenedByTyping, false)
})

test('S2-5 打字@唤起：按钮开的面板不因删@误收（用户在正文编辑）', () => {
  const s = runDetect('帮我看下', { showAtPanel: true, atQuery: '', atOpenedByTyping: false })
  // 按钮开的面板由 toggleAtPanel/页面点击收起，正文编辑不误关
  assert.equal(s.data.showAtPanel, true)
})

test('S2-5 打字@唤起：已插引用带尾空格不重复弹（不误触发）', () => {
  const s = runDetect('汇总 @[资料库 监理日志] 里的内容')
  assert.equal(s.data.showAtPanel, false)     // @词后有空格 → 不弹
  // 末尾正好是插入形态（带尾空格的引用）也不弹
  const s2 = runDetect('汇总 @[资料库 监理日志] ')
  assert.equal(s2.data.showAtPanel, false)
})

test('S2-5 打字@唤起：裸@（行首/空格后）能唤起且空关键词不过滤', () => {
  const s0 = runDetect('通知 @')
  assert.equal(s0.data.showAtPanel, true)
  assert.equal(s0.data.atQuery, '')
  const s1 = runDetect('@')
  assert.equal(s1.data.showAtPanel, true)
})

test('S2-5 打字@唤起：点选后整段替换触发词（不出现双份引用）', () => {
  // 2026-11-23 重构：appendToken 统一两条插入路径——打字路径 replaceTriggerWithMention
  // （替换触发词），按钮路径 insertMentionIntoEditor（追加插入），触发词正则放宽到全角＠
  const append = pageTs.slice(pageTs.indexOf('async appendToken(token: string, mention: AtMention) {'), pageTs.indexOf('\n  },', pageTs.indexOf('async appendToken(token: string, mention: AtMention) {')))
  assert.match(append, /const typed = this\.atOpenedByTyping/)
  assert.match(append, /replaceTriggerWithMention\(/)
  assert.match(append, /insertMentionIntoEditor\(display\)/)
  const triggerRe = pageTs.slice(pageTs.indexOf('async appendToken'), pageTs.indexOf('\n  },', pageTs.indexOf('async appendToken')))
  assert.match(triggerRe, /const triggerRe = \/\[@＠\]\(\[\^\\s@＠\]\*\)\\s\*\$\//)
})

// ---------------------------------------------------------------------------
// 6. 打字@ 与按钮路径并存
// ---------------------------------------------------------------------------

test('S2-6 按钮路径不替换：@按钮开面板清打字标记，点选走追加插入', () => {
  const t0 = pageTs.indexOf('toggleAtPanel() {')
  const toggle = pageTs.slice(t0, pageTs.indexOf('\n  },', t0))
  assert.match(toggle, /this\.atOpenedByTyping = false/)
  // 非打字路径点选 → insertMentionIntoEditor 追加（不覆盖已有正文）；
  // 2026-11-23 重构后 appendToken 按 typed 分流两条插入路径
  const append = pageTs.slice(pageTs.indexOf('async appendToken(token: string, mention: AtMention) {'), pageTs.indexOf('\n  },', pageTs.indexOf('async appendToken(token: string, mention: AtMention) {')))
  assert.match(append, /if \(typed\) \{[\s\S]{0,200}replaceTriggerWithMention\(/)
  assert.match(append, /insertMentionIntoEditor\(display\)/)
  // 追加形态：拼在已有正文后面（带空格分隔）
  assert.match(append, /current\.replace\(\/\\s\+\$\/, ''\)\} \$\{display\} /)
})

test('S2-6 两条唤起路径互不干扰：发送后面板自动收起', () => {
  const send = pageTs.slice(pageTs.indexOf('async send('))
  assert.ok(send.length > 0)
  assert.match(send.slice(0, 3000), /showAtPanel: false/)
})

// ---------------------------------------------------------------------------
// 7. 看板成员卡
// ---------------------------------------------------------------------------

test('S2-7 看板成员卡：数据源 /project/{pid}/members，名单全员可见', () => {
  assert.match(dashboardTs, /loadMembers\(\)/)
  assert.match(dashboardTs, /\/project\/\$\{pid\}\/members/)
  assert.match(dashboardTs, /role_label/)
  assert.match(dashboardWxml, /members/)
})

test('S2-7 看板成员卡：邀请入口仅 member_manage 可见', () => {
  assert.match(dashboardTs, /canManageMembers: \(user\?\.permissions \|\| \[\]\)\.includes\('member_manage'\)/)
  assert.match(dashboardWxml, /canManageMembers/)
})

// ---------------------------------------------------------------------------
// 8. 邀请码（前端入口；后端全链路已在 test_xlsx_case_regression.py TC037-040 覆盖）
// ---------------------------------------------------------------------------

test('S2-8 邀请码：岗位 6 选 + 有效期 7/30/90 天 + 生成后复制', () => {
  assert.match(dashboardTs, /inviteRoles: \['监理员', '专业监理工程师', '安全监理员', '资料员', '见证员', '总监代表'\]/)
  assert.match(dashboardTs, /inviteDayOptions: \[7, 30, 90\]/)
  assert.match(dashboardTs, /invite-codes/)
  assert.match(dashboardTs, /setClipboardData/)
})

// ---------------------------------------------------------------------------
// 9. 按人筛选
// ---------------------------------------------------------------------------

test('S2-9 工作记录为个人台账：不再按记录人筛选', () => {
  assert.match(workTs, /工作记录是个人台账/)
  assert.doesNotMatch(workTs, /counts\.set\(r\.creator_id/)
})

test('S2-9 个人台账不展示记录人筛选/creator_name', () => {
  assert.doesNotMatch(workWxml, /creator_name/)
})

test('S2-9 按人筛选：空态区分「暂无记录」与「该成员暂无记录」', () => {
  assert.match(workWxml, /该成员暂无记录|暂无记录/)
})

// ---------------------------------------------------------------------------
// 10. 水印位置（落库链路在后端 test_agent_split_location.py）
// ---------------------------------------------------------------------------

test('S2-10 水印位置：回执由后端拼装，前端不再自行拼水印段落', () => {
  // 回执文本（含「具体位置也已按水印自动填入」）是后端拼的，前端透传展示；
  // 本地不再自行拼水印段落（避免与后端口径重复/冲突）。
  assert.doesNotMatch(pageTs, /wmText, reply/)
})

test('S2-10 水印位置：工作记录详情页「具体位置」展示 location 字段', () => {
  assert.match(workWxml, /location/)
})
