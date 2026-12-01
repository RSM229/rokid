<template>
  <div class="page-pad login-page">
    <div class="hero">
      <div class="hero-title">工程监理智能体</div>
      <div class="hero-sub">{{ inApp ? '穗建通服务窗 · 自动登录' : '请从穗建通 APP 服务窗进入' }}</div>
    </div>

    <div class="act">
      <button class="btn-flat" :disabled="loading" @click="doLogin">
        {{ loading ? '正在登录…' : '穗建通一键登录' }}
      </button>
      <p v-if="error" class="error-text">{{ error }}</p>
      <p class="hint">
        服务窗内自动完成免登；若失败请检查穗建通登录状态后重试。
        凭证未下发阶段（503）为预期现象，联调后自动恢复。
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ssoExchange } from '../szjt/auth'
import { isInSzjtApp } from '../szjt/sdk'

const router = useRouter()
const loading = ref(false)
const error = ref('')
const inApp = ref(false)

function goNext() {
  var redirect = (router.currentRoute.value.query.redirect as string) || '/'
  router.replace(redirect)
}

function doLogin() {
  loading.value = true
  error.value = ''
  ssoExchange()
    .then(function () { goNext() })
    .catch(function (err: Error) { error.value = err.message || '登录失败' })
    .finally(function () { loading.value = false })
}

onMounted(function () {
  inApp.value = isInSzjtApp()
  // 服务窗环境：进入即自动免登（用户点开服务窗就是来干活的）
  if (inApp.value) doLogin()
})
</script>

<style scoped>
.login-page { display: flex; flex-direction: column; min-height: 100vh; justify-content: center; }
.hero { text-align: center; margin-bottom: 40px; }
.hero-title { font-size: 24px; font-weight: 700; color: var(--brand); }
.hero-sub { margin-top: 8px; font-size: 14px; color: var(--ink-sub); }
.act { max-width: 360px; margin: 0 auto; width: 100%; }
.hint { margin-top: 16px; }
.error-text { margin: 12px 0 0; }
</style>
