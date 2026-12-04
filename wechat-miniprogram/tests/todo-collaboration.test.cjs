const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const root = path.join(__dirname, '../miniprogram')
const app = JSON.parse(fs.readFileSync(path.join(root, 'app.json'), 'utf8'))
const agentPage = fs.readFileSync(path.join(root, 'pages/agent/index.ts'), 'utf8')
const agentTemplate = fs.readFileSync(path.join(root, 'pages/agent/index.wxml'), 'utf8')
const todoPage = fs.readFileSync(path.join(root, 'pages/todo/index.ts'), 'utf8')
const todoTemplate = fs.readFileSync(path.join(root, 'pages/todo/index.wxml'), 'utf8')
const composePage = fs.readFileSync(path.join(root, 'pages/todo/compose.ts'), 'utf8')
const composeTemplate = fs.readFileSync(path.join(root, 'pages/todo/compose.wxml'), 'utf8')
const kbPage = fs.readFileSync(path.join(root, 'pages/kb/index.ts'), 'utf8')
const kbTemplate = fs.readFileSync(path.join(root, 'pages/kb/index.wxml'), 'utf8')
const workPage = fs.readFileSync(path.join(root, 'pages/work/index.ts'), 'utf8')
const workTemplate = fs.readFileSync(path.join(root, 'pages/work/index.wxml'), 'utf8')

const tabBarComponent = fs.readFileSync(
  path.join(root, 'components/tab-bar/index.ts'), 'utf8',
)

test('todo is a registered ordinary page and not a bottom navigation tab', () => {
  assert.ok(app.pages.includes('pages/todo/index'))
  assert.equal((app.tabBar?.list || []).some(item => item.pagePath === 'pages/todo/index'), false)
})

test('待办入口在底部 tab 第 1 格，智能体页只保留待办数供问候语', () => {
  // 2026-11-16：入口从侧栏挪到底部 tab-bar，agent 页的抽屉入口与角标随之删除，
  // 只剩下 todoPendingCount 用于空态问候语。旧断言（data-url / todo-badge）已作废。
  assert.match(tabBarComponent, /key: 'todo', label: '待办事项'[\s\S]{0,60}'\/pages\/todo\/index'/)
  assert.doesNotMatch(agentTemplate, /data-url="\/pages\/todo\/index"/)
  assert.doesNotMatch(agentTemplate, /class="todo-badge"/)
  assert.doesNotMatch(agentTemplate, /class="todo-drawer-badge"/)
  // 待办数仍要被拉取，并真正参与问候语（否则这个字段就是死数据）
  assert.match(agentPage, /request<\{ pending_count: number \}>\('\/collaboration\/inbox\?view=action'\)/)
  assert.match(agentPage, /你有 \$\{todo\} 项待办等着处理/)
})

test('todo count refreshes on page return and when the drawer is opened', () => {
  const onShow = agentPage.match(/onShow\(\)[\s\S]*?(?=\n  onHide\()/)?.[0] || ''
  const openHistory = agentPage.match(/async openHistory\(\)[\s\S]*?(?=\n  \/\*\*)/)?.[0] || ''
  assert.match(onShow, /loadTodoPendingCount\(\)/)
  assert.match(openHistory, /loadTodoPendingCount\(\)/)
})

test('todo inbox has actionable, tracking, sent, and legacy task views with empty states', () => {
  for (const view of ['action', 'cc', 'sent', 'done', 'tasks']) assert.ok(todoPage.includes(`key: '${view}'`))
  assert.match(todoTemplate, /当前没有待处理事项/)
  assert.match(todoTemplate, /当前没有抄送事项/)
  assert.match(todoTemplate, /当前没有发出的事项/)
  assert.match(todoTemplate, /还没有处理记录/)
  assert.match(todoTemplate, /当前没有符合条件的派单/)
})

test('opening a collaboration detail does not complete or remove its pending item', () => {
  const openDetail = todoPage.match(/async openDetailById\([\s\S]*?(?=\n  async remindItem)/)?.[0] || ''
  assert.match(openDetail, /\/collaboration\/\$\{id\}/)
  assert.doesNotMatch(openDetail, /\/resolve|item\.status\s*=/)
  assert.match(todoPage, /onShow\(\)[\s\S]{0,520}this\.load\(\)/)
})

test('todo detail uses server business labels and keeps deleted-object history readable', () => {
  assert.match(todoTemplate, /item\.status_label/)
  assert.match(todoTemplate, /item\.mode_label/)
  assert.match(todoTemplate, /item\.action_label/)
  assert.match(todoTemplate, /detail\.object_deleted/)
  assert.match(todoTemplate, /关联业务对象已删除，仅保留协作记录/)
  assert.match(todoTemplate, /item\.action_label \|\| item\.action/)
  assert.match(todoTemplate, /item\.actor_name/)
  assert.match(todoPage, /if \(detail\.object_deleted\)/)
})

test('completion gives a result summary and keeps the item in a real completed inbox', () => {
  assert.match(todoTemplate, /completion-mask/)
  assert.match(todoTemplate, /completion\.eyebrow/)
  assert.match(todoPage, /eyebrow: '处理结果'/)
  assert.match(todoPage, /label: '处理记录'/)
  assert.match(todoTemplate, /返回待办/)
  assert.match(todoTemplate, /查看工作记录/)
  assert.match(todoTemplate, /查看工作文书/)
  assert.match(todoTemplate, /完成于/)
  assert.match(todoPage, /buildCompletion\(/)
  assert.match(todoPage, /checkCompletedAfterBusiness\(/)
  assert.match(todoPage, /pendingCheckId/)
  assert.match(todoPage, /completion, collabActionId: 0/)
  assert.match(todoPage, /note \|\| '已完成'/)
  assert.match(todoPage, /请填写驳回原因/)
})

test('compose sends a stable idempotency key for network retries', () => {
  assert.match(composePage, /clientRequestId/)
  assert.match(composePage, /client_request_id: this\.data\.clientRequestId/)
  const submit = composePage.match(/async submit\(\)[\s\S]*/)?.[0] || ''
  assert.match(submit, /client_request_id/)
})

test('compose hydrates the real business object instead of trusting a route title', () => {
  assert.match(composePage, /request<WorkRecordContext>\(`\/work-record\/\$\{objectId\}`\)/)
  assert.match(composePage, /request<DocumentContext>\(`\/document\/\$\{objectId\}`\)/)
  assert.match(composePage, /request<Member\[\]>\('\/collaboration\/members'\)/)
  assert.doesNotMatch(composePage, /options\.title|objectTitle/)
  assert.doesNotMatch(workPage, /compose\?type=work_record&id=\$\{detail\.id\}&title=/)
  assert.doesNotMatch(fs.readFileSync(path.join(root, 'pages/documents/detail.ts'), 'utf8'), /compose\?type=document&id=\$\{doc\.id\}&title=/)
})

test('compose separates responsibility, signoff and non-blocking CC semantics', () => {
  assert.match(composeTemplate, /负责人/)
  assert.match(composeTemplate, /主要跟踪人/)
  assert.match(composeTemplate, /同时抄送给/)
  assert.match(composeTemplate, /不承担处理责任/)
  assert.match(composeTemplate, /不计入待办/)
  assert.match(composePage, /待我处理/)
  assert.match(composeTemplate, /仅显示当前文书尚未完成的必签项/)
  assert.match(composeTemplate, /objectLoading/)
  assert.match(composeTemplate, /objectError/)
  assert.match(composeTemplate, /membersError/)
})

test('kb home switches between project archive and personal library', () => {
  // 2026-11-27 口径变更：资料库分「项目资料 / 我的资料」两个库。
  // 项目资料 = 项目档案库（在岗成员全员可见，由后端按 ProjectMember 同步）；
  // 我的资料 = 个人库（仅本人）。旧断言「首页不得出现项目档案库」已作废。
  assert.match(kbPage, /kb\/project-archive/)
  assert.match(kbPage, /kb\/mine/)
  assert.match(kbTemplate, /项目资料/)
  assert.match(kbTemplate, /我的资料/)
  // 默认仍停在个人库，避免老用户打开资料库看到空的项目库
  assert.match(kbPage, /key: 'personal'/)
})

test('work-record page no longer exposes a separate document-management entry', () => {
  assert.doesNotMatch(workTemplate, /文书管理|openDocuments/)
  assert.doesNotMatch(workPage, /openDocuments\(\)/)
})

test('todo badge refreshes after project switch and clears on lookup failure', () => {
  const pickProject = agentPage.match(/async pickProject\([\s\S]*?(?=\n  \},)/)?.[0] || ''
  const loader = agentPage.match(/async loadTodoPendingCount\([\s\S]*?(?=\n  \},)/)?.[0] || ''
  assert.match(pickProject, /loadTodoPendingCount\(\)/)
  assert.match(loader, /catch \{[\s\S]{0,120}todoPendingCount: 0/)
})

test('inbox tabs show server counts and use real pagination', () => {
  assert.match(todoPage, /collaboration\.counts/)
  assert.match(todoPage, /views = this\.data\.views\.map/)
  assert.match(todoPage, /limit=30&offset=/)
  assert.match(todoPage, /Boolean\(collaboration\.has_more\)/)
  assert.match(todoPage, /loadMore\(\)/)
  assert.match(todoTemplate, /item\.count/)
  assert.match(todoTemplate, /99\+/)
  assert.match(todoTemplate, /显示更多/)
})

test('inbox exposes collaboration status filters without mislabeling CC as action', () => {
  assert.match(todoPage, /collabStatusOptions/)
  assert.match(todoPage, /进行中/)
  assert.match(todoTemplate, /onCollabStatusChange/)
  assert.match(todoTemplate, /collabStatuses\[collabStatusIndex\]/)
})

test('todo detail surfaces deadline, resolution, cc read state and reminder controls', () => {
  assert.match(todoTemplate, /deadline_label/)
  assert.match(todoTemplate, /deadline_state/)
  assert.match(todoTemplate, /detail\.resolution/)
  assert.match(todoTemplate, /cc_recipients/)
  assert.match(todoTemplate, /未读/)
  assert.match(todoTemplate, /detail\.can_remind/)
  assert.match(todoTemplate, /remind_available_text/)
  assert.match(todoPage, /\/collaboration\/\$\{detail\.id\}\/remind/)
})

test('todo detail uses server permission projections for actions', () => {
  assert.match(todoTemplate, /detail\.can_resolve/)
  assert.match(todoTemplate, /detail\.can_transfer/)
  assert.match(todoTemplate, /detail\.can_cancel/)
  assert.match(todoTemplate, /detail\.is_signoff/)
})
test('transfer supports optional CC recipients and a stable retry key', () => {
  const transfer = composePage.match(/if \(this\.data\.isTransfer\)[\s\S]*?(?=\n      \} else \{)/)?.[0] || ''
  assert.match(transfer, /cc_recipient_ids: this\.data\.ccMemberIds/)
  assert.match(transfer, /client_request_id: this\.data\.clientRequestId/)
  assert.match(composeTemplate, /isTransfer \? '抄送给'/)
  assert.match(composeTemplate, /抄送人不承担处理责任/)
})
