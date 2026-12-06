#!/usr/bin/env node
/* P0 静态基线：源码规模、setData 热点、合成 payload 下界。
 * 不是真机测量；真实 setData/render/storage 耗时仍标 INCONCLUSIVE。
 */
const fs = require('fs');
const path = require('path');

const root = path.resolve(__dirname, '..', 'wechat-miniprogram', 'miniprogram');
const read = (relative) => fs.readFileSync(path.join(root, relative), 'utf8');
const count = (text, re) => (text.match(re) || []).length;
const countCode = (text, re) => text.split('\n')
  .filter((line) => !line.trim().startsWith('//'))
  .filter((line) => re.test(line)).length;

const page = read('pages/agent/index.ts');
const wxml = read('pages/agent/index.wxml');
const wxss = read('pages/agent/index.wxss');

const message = {
  role: 'assistant',
  text: '施工记录与监理旁站内容。'.repeat(120), // ~2400 字
  cards: [],
  images: [],
  progressEvents: [{ eventId: 'e1', title: '步骤', detail: { tool_calls: 1 } }],
};

const bytes = (value) => Buffer.byteLength(JSON.stringify(value), 'utf8');
const payloads = {};
for (const n of [1, 10, 30]) {
  payloads[`${n}_messages`] = bytes(Array.from({ length: n }, () => message));
}

// storage: 30 个会话 × 每个 10 条消息；只是 JSON 下界，不含 blocks/segments。
const session = { id: 1, title: '会话', messages: Array.from({ length: 10 }, () => message) };
payloads.storage_30_sessions_x_10_messages = bytes(Array.from({ length: 30 }, () => session));

const result = {
  files: {
    index_ts_bytes: Buffer.byteLength(page, 'utf8'),
    index_wxml_bytes: Buffer.byteLength(wxml, 'utf8'),
    index_wxss_bytes: Buffer.byteLength(wxss, 'utf8'),
  },
  counts: {
    setData_calls: countCode(page, /setData\(/),
    full_messages_writes: countCode(page, /setData\(\{\s*messages/),
    saveCurrentSession_calls: countCode(page, /saveCurrentSession\(/),
    storage_sync_calls: countCode(page, /setStorageSync/),
    wxml_wx_for: count(wxml, /wx:for="/g),
    wxml_wx_for_item: count(wxml, /wx:for-item=/g),
    wxss_rules: count(wxss, /^\./gm),
  },
  synthetic_payload_bytes_lower_bound: payloads,
};

console.log(JSON.stringify(result, null, 2));
