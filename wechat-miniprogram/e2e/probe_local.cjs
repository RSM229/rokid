const automator = require('miniprogram-automator')
;(async () => {
  const mp = await automator.connect({ wsEndpoint: 'ws://127.0.0.1:9420' })
  const page = await mp.reLaunch('/pages/agent/index')
  await page.waitFor(2000)
  await (await page.$('.model-chip')).tap()
  await page.waitFor(500)
  const items = await page.$$('.model-menu-item')
  const target = (await Promise.all(items.map(async it => ({ it, m: await it.attribute('data-model') })))).find(x => x.m === 'deepseek-v4.1-flash')
  if (!target) throw new Error('没找到本地 DS 模型')
  await target.it.tap()
  await page.waitFor(600)
  console.log('model now', (await page.data()).currentModel)
  await page.setData({ useEditor: false }); await page.waitFor(400)
  const before = (await page.data()).messages.length
  await (await page.$('.chat-textarea')).input('你好，简单介绍一下你自己')
  await (await page.$('.send-fab')).tap()
  for (let i=0;i<70;i++) {
    await page.waitFor(1000)
    const d = await page.data()
    if (!d.loading && d.messages.length > before) { console.log('REPLY:', d.messages[d.messages.length-1].text.slice(0,200)); break }
  }
  await mp.disconnect()
})().catch(e => { console.error('ERR', e.message); process.exit(1) })
