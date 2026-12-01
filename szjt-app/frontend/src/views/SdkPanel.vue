<template>
  <div class="panel">
    <header class="topbar">
      <button class="back" @click="$router.back()">‹ 返回</button>
      <div class="t">umSdk 能力演示</div>
      <span class="spacer"></span>
    </header>

    <div class="env" :class="{ ok: sdkReady, bad: !sdkReady }">
      <template v-if="sdkReady">SDK 就绪 · 可调用以下能力（仅穗建通 APP 内生效）</template>
      <template v-else>SDK 未就绪：{{ envError || '初始化中…' }}。以下调用将走 mock/失败。</template>
    </div>

    <section class="group" v-for="g in groups" :key="g.title">
      <div class="gtitle">{{ g.title }}</div>
      <div class="item" v-for="item in g.items" :key="item.key">
        <div class="meta">
          <div class="name">{{ item.name }}</div>
          <div class="api">umSdk.{{ item.api }}</div>
        </div>
        <button class="run" :disabled="running === item.key" @click="run(item)">
          {{ running === item.key ? '调用中…' : '调用' }}
        </button>
      </div>
    </section>

    <div class="card log">
      <div class="gtitle">调用日志（最近 {{ logs.length }} 条）<button class="clear" @click="logs = []">清空</button></div>
      <div class="entry" v-for="(l, i) in logs" :key="i" :class="l.level">
        <div class="head">
          <span class="lv">{{ l.level === 'ok' ? '✓' : l.level === 'err' ? '✗' : '·' }}</span>
          <span class="api">{{ l.api }}</span>
          <span class="time">{{ l.time }}</span>
        </div>
        <pre class="body">{{ l.text }}</pre>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { initSdk } from '../szjt/sdk'
import type { UmSdk } from '../szjt/types'

interface DemoItem {
  key: string
  name: string
  api: string
  run: (sdk: UmSdk) => void
}
interface Group { title: string; items: DemoItem[] }

const sdk = ref<UmSdk | null>(null)
const sdkReady = ref(false)
const envError = ref('')
const running = ref('')
const logs = ref<{ level: string; api: string; time: string; text: string }[]>([])

function log(level: string, api: string, text: string) {
  var d = new Date()
  var pad = function (n: number) { return (n < 10 ? '0' + n : '' + n) }
  logs.value.unshift({
    level: level, api: api,
    time: pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds()),
    text: text
  })
  if (logs.value.length > 50) logs.value.pop()
}

function pretty(x: any): string {
  if (x === null) return 'null'
  if (typeof x === 'string') {
    try { return JSON.stringify(JSON.parse(x), null, 2) } catch (e) { return x }
  }
  try { return JSON.stringify(x, null, 2) } catch (e) { return String(x) }
}

/** 通用执行器：包装 success/fail，统一记录日志 */
function exec(api: string, invoke: (cb: { success: (r: any) => void; fail: (e?: any, r?: string) => void }) => void) {
  running.value = api
  invoke({
    success: function (res: any) { running.value = ''; log('ok', api, pretty(res)) },
    fail: function (err: any, reason: string) { running.value = ''; log('err', api, (reason || '') + '\n' + pretty(err)) }
  })
}

function needSdk(item: DemoItem) {
  if (!sdk.value) { log('err', item.api, 'SDK 未就绪（不在穗建通 APP 内？）'); return false }
  return true
}

function simple(api: string, extra?: any): DemoItem['run'] {
  return function (s: UmSdk) {
    var fn = (s as any)[api]
    if (typeof fn !== 'function') { log('err', api, '当前 SDK 版本无此方法'); return }
    var opts: any = extra || {}
    opts.success = function (res: any) { running.value = ''; log('ok', api, pretty(res)) }
    opts.fail = function (err: any, reason: string) { running.value = ''; log('err', api, (reason || '') + '\n' + pretty(err)) }
    running.value = api
    try { fn.call(s, opts) } catch (e: any) { running.value = ''; log('err', api, String(e)) }
  }
}

const groups: Group[] = [
  {
    title: '身份与框架',
    items: [
      { key: 'getToken', name: '获取框架 token', api: 'getToken', run: simple('getToken') },
      { key: 'getSessionStorage', name: '获取框架会话信息', api: 'getSessionStorage', run: simple('getSessionStorage') },
      { key: 'reStartLogin', name: '刷新 token', api: 'reStartLogin', run: simple('reStartLogin') }
    ]
  },
  {
    title: '界面与导航',
    items: [
      { key: 'setNavigation', name: '设置导航栏标题', api: 'setNavigation', run: simple('setNavigation', { title: '能力演示中', hidden: 0 }) },
      { key: 'preRefresh', name: '返回上级页面', api: 'preRefresh', run: simple('preRefresh', { type: 1 }) },
      { key: 'openLink', name: '打开新 H5 页面', api: 'openLink', run: simple('openLink', { title: '示例页', url: location.origin + location.pathname + '#/home' }) }
    ]
  },
  {
    title: '拍照与文件',
    items: [
      { key: 'takePhoto', name: '调起拍照（返回本地路径）', api: 'takePhoto', run: simple('takePhoto') },
      { key: 'scanCodeCard', name: '扫描二维码', api: 'scanCodeCard', run: simple('scanCodeCard', { isShowAlbum: false }) },
      { key: 'scanFile', name: '文件在线预览', api: 'scanFile', run: simple('scanFile', { downloadurl: 'https://doc.gz-szcj.com/assets/logo.png', filename: 'logo.png' }) },
      { key: 'fileDownLoadNew', name: '文件下载到本地', api: 'fileDownLoadNew', run: simple('fileDownLoadNew', { downLoadUrl: 'https://doc.gz-szcj.com/assets/logo.png', fileName: 'logo.png' }) },
      { key: 'showPhotos', name: '图片大图预览', api: 'showPhotos', run: simple('showPhotos', { imgs: ['https://doc.gz-szcj.com/assets/logo.png'], index: 0 }) },
      { key: 'savePhotoToAlbum', name: '保存图片到相册', api: 'savePhotoToAlbum', run: simple('savePhotoToAlbum', { downloadurl: 'https://doc.gz-szcj.com/assets/logo.png' }) }
    ]
  },
  {
    title: '定位与轨迹',
    items: [
      { key: 'getLocation', name: '获取当前位置（BD09）', api: 'getLocation', run: simple('getLocation') },
      { key: 'getIsVirtualPositioning', name: '虚拟定位检测', api: 'getIsVirtualPositioning', run: simple('getIsVirtualPositioning') },
      { key: 'getNetworkConnectType', name: '网络状态', api: 'getNetworkConnectType', run: simple('getNetworkConnectType') },
      { key: 'navigationto', name: '拉起地图导航', api: 'navigationto', run: simple('navigationto', { type: '1', longitude: '113.27', latitude: '23.13', address: '广州市住建局' }) },
      { key: 'reportLocationPoint', name: '单点上报（位置码 LOC）', api: 'reportLocationPoint', run: simple('reportLocationPoint', { bizType: 'PATROL' }) },
      { key: 'startLocationTrack', name: '开启轨迹跟采', api: 'startLocationTrack', run: function (s: UmSdk) { simple('startLocationTrack', { bizType: 'PATROL', interval: 5000 })(s) } },
      { key: 'stopLocationTrack', name: '结束轨迹跟采', api: 'stopLocationTrack', run: function (s: UmSdk) {
        exec('stopLocationTrack', function (cb) {
          var p = (s as any).stopLocationTrack({})
          if (p && typeof p.then === 'function') {
            p.then(function (res: any) { cb.success(res) }).catch(function (e: any) { cb.fail(e) })
          }
        })
      } }
    ]
  },
  {
    title: '硬件能力',
    items: [
      { key: 'startSign', name: '拉起手写签名', api: 'startSign', run: simple('startSign') },
      { key: 'getSignaturePhoto', name: '读取已录入签名', api: 'getSignaturePhoto', run: simple('getSignaturePhoto') },
      { key: 'checkNfcEnable', name: 'NFC 状态查询', api: 'checkNfcEnable', run: simple('checkNfcEnable') },
      { key: 'startNfcScan', name: 'NFC 读标签', api: 'startNfcScan', run: simple('startNfcScan') },
      { key: 'stopNfcScan', name: 'NFC 停止读卡', api: 'stopNfcScan', run: simple('stopNfcScan') },
      { key: 'checkBtEnable', name: '蓝牙可用性检测', api: 'checkBtEnable', run: simple('checkBtEnable', { openAlert: '0' }) },
      { key: 'getBtDeviceList', name: '扫描附近蓝牙设备', api: 'getBtDeviceList', run: simple('getBtDeviceList', { scanClassic: '0' }) },
      { key: 'faceCompare', name: '人脸比对（活体）', api: 'faceCompare', run: simple('faceCompare', {}) },
      { key: 'getVerifyInfo', name: '实名认证（eKYC+活体）', api: 'getVerifyInfo', run: simple('getVerifyInfo') }
    ]
  },
  {
    title: '权限与杂项',
    items: [
      { key: 'getCameraAuth', name: '相机权限', api: 'getCameraAuth', run: simple('getCameraAuth') },
      { key: 'getAlbumAuth', name: '相册权限', api: 'getAlbumAuth', run: simple('getAlbumAuth') },
      { key: 'getLocationAuth', name: '定位权限', api: 'getLocationAuth', run: simple('getLocationAuth') },
      { key: 'call', name: '拨打电话', api: 'call', run: simple('call', { phone: '12345' }) },
      { key: 'setH5Data', name: '原生暂存数据写入', api: 'setH5Data', run: simple('setH5Data', { key: 'demo', value: 'hello' }) }
    ]
  }
]

function run(item: DemoItem) {
  if (!needSdk(item)) return
  if (sdk.value) item.run(sdk.value)
}

var btHandler = function (device: any) { log('ok', 'onBtDeviceFound', pretty(device)) }

onMounted(function () {
  initSdk().then(function (s: UmSdk) {
    sdk.value = s
    sdkReady.value = true
    try { s.on('onBtDeviceFound', btHandler) } catch (e) { /* ignore */ }
  }).catch(function (err: Error) {
    envError.value = err.message
  })
})
onUnmounted(function () {
  if (sdk.value) { try { sdk.value.off('onBtDeviceFound', btHandler) } catch (e) { /* ignore */ } }
  try { if (sdk.value) (sdk.value as any).stopNfcScan({ success: function () {}, fail: function () {} }) } catch (e) { /* ignore */ }
})
</script>

<style scoped>
.panel { padding: 0 16px 32px; }
.topbar { display: flex; align-items: center; padding: 14px 0; }
.back { border: 0; background: transparent; color: var(--brand); font-size: 15px; padding: 6px 4px 6px 0; }
.topbar .t { font-size: 17px; font-weight: 600; }
.spacer { width: 44px; }
.env { border-radius: 10px; padding: 10px 12px; font-size: 12.5px; margin-bottom: 14px; }
.env.ok { background: #e8f5ee; color: var(--ok); }
.env.bad { background: #fdeeea; color: var(--err); }
.group { margin-bottom: 14px; }
.gtitle { font-size: 12.5px; color: var(--text-sub); margin: 10px 2px 6px; }
.item {
  display: flex; align-items: center; justify-content: space-between;
  background: var(--card); border-radius: 10px; padding: 11px 12px; margin-bottom: 7px;
}
.meta .name { font-size: 14.5px; font-weight: 500; }
.meta .api { font-size: 11px; color: var(--text-sub); font-family: Consolas, monospace; }
.run {
  border: 0; background: var(--brand); color: #fff; border-radius: 8px;
  padding: 7px 16px; font-size: 13px; flex-shrink: 0;
}
.run:disabled { opacity: .5; }
.log { padding: 12px; }
.card { background: var(--card); border-radius: 14px; box-shadow: 0 1px 4px rgba(0,0,0,.04); }
.clear { float: right; border: 0; background: transparent; color: var(--text-sub); font-size: 12px; }
.entry { border-top: 1px solid var(--line); padding: 8px 0 4px; }
.entry .head { display: flex; gap: 8px; align-items: baseline; }
.lv { width: 14px; }
.entry.ok .lv { color: var(--ok); }
.entry.err .lv { color: var(--err); }
.api { font-size: 11.5px; font-family: Consolas, monospace; color: var(--text-sub); }
.time { margin-left: auto; font-size: 11px; color: var(--text-sub); }
.body {
  margin: 4px 0 6px 22px; background: var(--bg); border-radius: 6px;
  padding: 8px; font-size: 11.5px; max-height: 180px; overflow: auto;
  white-space: pre-wrap; word-break: break-all; font-family: Consolas, monospace;
}
</style>
