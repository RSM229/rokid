<template>
  <div class="page login">
    <div class="hero">
      <div class="logo">穗</div>
      <div class="title">穗建通 · 服务窗示例应用</div>
      <div class="subtitle">统一应用集成框架 · SSO 单点登录演示</div>
    </div>

    <div class="card">
      <div class="row" :class="{ pending: envChecking }">
        <span class="k">SDK 环境</span>
        <span class="v">{{ envText }}</span>
      </div>
      <div class="row" v-if="env.loadError">
        <span class="k">加载错误</span>
        <span class="v err">{{ env.loadError }}</span>
      </div>
      <div class="row" v-if="sdkSession.userName">
        <span class="k">框架用户</span>
        <span class="v">{{ sdkSession.userName }} {{ sdkSession.mobile }}</span>
      </div>

      <button class="primary" :disabled="busy" @click="doLogin">
        {{ busy ? '登录中…' : '单点登录（SSO）' }}
      </button>
      <button class="ghost" v-if="!busy && errorMsg" @click="doLogin">重试</button>
      <div class="msg err" v-if="errorMsg">{{ errorMsg }}</div>
      <div class="msg sub" v-if="hint">{{ hint }}</div>

      <div class="tip">
        <p>· 正常流程：需在「穗建通 APP」内打开本服务窗页面，SDK 自动取框架 token 完成免登。</p>
        <p>· 浏览器直接打开时 SDK 不生效（文档红线：调试必须在 APP 内进行），后端将返回 mock 用户用于联调。</p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { initSdk, isInSzjtApp } from '../szjt/sdk'
import { ssoExchange, fetchSdkSession, getToken } from '../szjt/auth'
import type { SdkSession, UmSdk } from '../szjt/types'

const router = useRouter()
const busy = ref(false)
const envChecking = ref(true)
const errorMsg = ref('')
const hint = ref('')
const sdkSession = ref<Partial<SdkSession>>({})

const env = reactive({
  sdkLoaded: false,
  inSzjtApp: isInSzjtApp(),
  loadError: ''
})

const envText = computed(function () {
  if (envChecking.value) return '检测中…'
  if (env.loadError) return '不可用'
  if (env.sdkLoaded) return '已就绪（穗建通 APP 环境）'
  return '浏览器环境（SDK 未注入）'
})

onMounted(function () {
  // 已有登录态直接进首页
  if (getToken()) { router.replace('/home'); return }
  initSdk()
    .then(function (sdk: UmSdk) {
      env.sdkLoaded = true
      envChecking.value = false
      fetchSdkSession(sdk).then(function (s) { sdkSession.value = s })
    })
    .catch(function (err: Error) {
      env.loadError = err.message || String(err)
      envChecking.value = false
      hint.value = '当前环境无穗建通 SDK，将使用 mock 用户登录（仅限联调）'
    })
})

function doLogin() {
  busy.value = true
  errorMsg.value = ''
  ssoExchange()
    .then(function () { router.replace('/home') })
    .catch(function (err: Error) {
      busy.value = false
      errorMsg.value = err.message || String(err)
    })
}
</script>

<style scoped>
.login { padding: 48px 20px 24px; }
.hero { text-align: center; margin-bottom: 28px; }
.logo {
  width: 72px; height: 72px; margin: 0 auto 14px; border-radius: 18px;
  background: linear-gradient(135deg, var(--brand), var(--brand-dark));
  color: #fff; font-size: 34px; font-weight: 700; line-height: 72px;
}
.title { font-size: 19px; font-weight: 600; }
.subtitle { color: var(--text-sub); font-size: 13px; margin-top: 4px; }
.card {
  background: var(--card); border-radius: 14px; padding: 18px 16px;
  box-shadow: 0 1px 4px rgba(0,0,0,.04);
}
.row { display: flex; justify-content: space-between; padding: 9px 2px; border-bottom: 1px solid var(--line); font-size: 14px; }
.row .k { color: var(--text-sub); }
.row .v { font-weight: 500; }
.row .v.err { color: var(--err); font-size: 12px; max-width: 60%; text-align: right; }
button.primary {
  width: 100%; margin-top: 18px; padding: 13px 0; border: 0; border-radius: 10px;
  background: var(--brand); color: #fff; font-size: 16px; font-weight: 600;
}
button.primary:disabled { opacity: .55; }
button.ghost {
  width: 100%; margin-top: 10px; padding: 11px 0; border: 1px solid var(--brand);
  border-radius: 10px; background: transparent; color: var(--brand); font-size: 15px;
}
.msg { margin-top: 12px; font-size: 13px; }
.msg.err { color: var(--err); }
.msg.sub { color: var(--warn); }
.tip { margin-top: 16px; padding-top: 12px; border-top: 1px dashed var(--line); }
.tip p { margin: 4px 0; font-size: 12px; color: var(--text-sub); }
</style>
