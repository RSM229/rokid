<template>
  <div class="page home">
    <header class="topbar">
      <div class="who">
        <div class="name">{{ user ? user.userName : '未知用户' }}</div>
        <div class="sub">{{ user ? maskedPhone : '' }} · {{ user && user.source === 'mock' ? 'mock 登录' : '穗建通 SSO' }}</div>
      </div>
      <button class="logout" @click="doLogout">退出</button>
    </header>

    <div class="grid">
      <div class="tile" @click="$router.push('/demo')">
        <div class="ic">🔧</div>
        <div class="t">SDK 能力演示</div>
        <div class="d">签名 / 人脸 / NFC / 蓝牙 / 定位轨迹 / 拍照…</div>
      </div>
    </div>

    <div class="card">
      <div class="sec">接入状态</div>
      <div class="row"><span class="k">本地登录态</span><span class="v ok">有效</span></div>
      <div class="row"><span class="k">框架 token 交换</span><span class="v">{{ user && user.source === 'mock' ? '未走通（mock）' : '成功' }}</span></div>
      <div class="row"><span class="k">appCode / AppKey</span><span class="v warn">待穗建通下发</span></div>
      <div class="note">
        下一步：把本页 URL 提交穗建通管理员注册服务窗（需 LOGO + 主页 URL），拿 AppKey/AppSecret/windowsId 后
        填入 backend/.env 即切换真实 SSO。
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { getUser, clearSession } from '../szjt/auth'
import { initSdk } from '../szjt/sdk'
import type { UmSdk } from '../szjt/types'

const router = useRouter()
const user = getUser()

const maskedPhone = computed(function () {
  if (!user || !user.phone) return ''
  var p = user.phone
  return p.length === 11 ? p.slice(0, 3) + '****' + p.slice(7) : p
})

// 进入首页即接管导航栏（服务窗完整展示模式下的典型用法）
initSdk().then(function (sdk: UmSdk) {
  try {
    sdk.setNavigation({ title: '服务窗示例', hidden: 0 })
  } catch (e) { /* 非 APP 环境忽略 */ }
}).catch(function () { /* ignore */ })

function doLogout() {
  initSdk().then(function (sdk: UmSdk) {
    try { sdk.logout({ success: function () {}, fail: function () {} }) } catch (e) { /* ignore */ }
  }).catch(function () { /* ignore */ })
  clearSession()
  router.replace('/')
}
</script>

<style scoped>
.home { padding: 0 16px 24px; }
.topbar {
  display: flex; align-items: center; justify-content: space-between;
  padding: 18px 4px 16px;
}
.name { font-size: 18px; font-weight: 600; }
.sub { color: var(--text-sub); font-size: 12px; margin-top: 2px; }
.logout {
  border: 1px solid var(--line); background: var(--card); color: var(--text-sub);
  padding: 7px 16px; border-radius: 8px; font-size: 13px;
}
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 16px; }
.tile {
  grid-column: 1 / -1;
  background: linear-gradient(135deg, var(--brand), var(--brand-dark));
  border-radius: 14px; padding: 20px 16px; color: #fff;
}
.ic { font-size: 26px; }
.t { font-size: 17px; font-weight: 600; margin-top: 6px; }
.d { font-size: 12px; opacity: .85; margin-top: 4px; }
.card { background: var(--card); border-radius: 14px; padding: 6px 16px 14px; box-shadow: 0 1px 4px rgba(0,0,0,.04); }
.sec { font-size: 13px; color: var(--text-sub); padding: 12px 0 2px; }
.row { display: flex; justify-content: space-between; padding: 8px 0; border-bottom: 1px solid var(--line); font-size: 14px; }
.k { color: var(--text-sub); }
.v.ok { color: var(--ok); } .v.warn { color: var(--warn); }
.note { font-size: 12px; color: var(--text-sub); line-height: 1.6; padding-top: 12px; }
</style>
