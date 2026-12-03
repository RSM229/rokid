const path = require('path')
const fs = require('fs')
const automator = require('miniprogram-automator')

const CLI = 'C:/Program Files (x86)/Tencent/微信web开发者工具/cli.bat'
const PROJECT = path.resolve(__dirname, '..')
const API = 'https://www.baize.gdces.cn/api'
const SCOPE = encodeURIComponent(API)
const TOKEN_KEY = `gdjl_${SCOPE}_access_token`
const USER_KEY = `gdjl_${SCOPE}_user_info`
const OUT_DIR = path.resolve(__dirname, '..', '..', 'docs')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function login() {
  const res = await fetch(`${API}/auth/login`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ username: 'chief', password: 'admin123' }),
  })
  if (!res.ok) throw new Error(`login HTTP ${res.status}`)
  return res.json()
}

async function snapshot(mp, route, file) {
  const page = await mp.reLaunch(route)
  await sleep(3500)
  const current = await mp.currentPage()
  const data = await current.data()
  const buttons = await current.$$('button')
  const texts = []
  for (const button of buttons.slice(0, 12)) {
    try { texts.push(await button.text()) } catch (e) { texts.push('') }
  }
  const shot = path.join(OUT_DIR, file)
  await mp.screenshot({ path: shot })
  return { route, current: current.path, dataKeys: Object.keys(data || {}), buttonCount: buttons.length, buttonTexts: texts, screenshot: shot }
}

;(async () => {
  const auth = await login()
  const user = auth.user || {
    id: 1, username: 'chief', real_name: 'csm', role: 'admin',
    project_id: 15, project_name: '沙盛四路等四条道路工程', permissions: [],
  }
  const report = { at: new Date().toISOString(), login: Boolean(auth.access_token), pages: [] }
  const mp = process.env.AUTOMATOR_CONNECT
    ? await automator.connect({ wsEndpoint: 'ws://127.0.0.1:9421' })
    : await automator.launch({
        cliPath: CLI, projectPath: PROJECT, port: 9421, timeout: 120000, trustProject: true,
      })
  try {
    await mp.callWxMethod('setStorageSync', TOKEN_KEY, auth.access_token)
    await mp.callWxMethod('setStorageSync', USER_KEY, user)
    report.pages.push(await snapshot(mp, '/pages/work/index', '页面冒烟-工作记录.png'))
    report.pages.push(await snapshot(mp, '/pages/todo/index', '页面冒烟-待办中心.png'))
    report.ok = report.pages.every((p) => p.current === p.route)
  } finally {
    await mp.close()
  }
  fs.writeFileSync(path.join(OUT_DIR, '页面冒烟-2026-12-04.json'), JSON.stringify(report, null, 2), 'utf8')
  console.log(JSON.stringify(report, null, 2))
})().catch((err) => {
  console.error(err && err.stack ? err.stack : err)
  process.exit(1)
})
