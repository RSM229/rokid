<template>
  <div class="app">
    <router-view />
  </div>
</template>

<script setup lang="ts">
// 根组件：仅承载路由出口。登录守卫在 router.beforeEach 已处理。
</script>

<style>
:root {
  /* 对齐小程序平面极简视觉（jl 设计语言），非穗建通绿 */
  --brand: #0a2e5c;
  --brand-soft: #2f5d8a;
  --bg: #f2f4f7;
  --card: #ffffff;
  --ink: #11131a;
  --ink-sub: #8a94a6;
  --line: rgba(17, 19, 26, 0.08);
  --ok: #0f9960;
  --warn: #c8862a;
  --err: #b93838;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
html, body { margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
  background: var(--bg);
  color: var(--ink);
  font-size: 15px;
  line-height: 1.55;
}
.app { min-height: 100vh; max-width: 560px; margin: 0 auto; }
button { font-family: inherit; }

/* 通用平面组件（对齐小程序 .btn-flat/.card-flat 令牌） */
.card-flat {
  background: var(--card);
  border-radius: 20rpx;
  border-radius: 10px;
  padding: 14px 16px;
  border: 1px solid var(--line);
}
.btn-flat {
  display: block;
  width: 100%;
  height: 48px;
  border-radius: 24px;
  border: none;
  background: var(--brand);
  color: #fff;
  font-size: 16px;
  font-weight: 600;
}
.btn-flat:disabled { opacity: 0.5; }
.btn-flat-ghost {
  display: block;
  width: 100%;
  height: 48px;
  border-radius: 24px;
  border: 1px solid var(--brand-soft);
  background: transparent;
  color: var(--brand-soft);
  font-size: 16px;
}
.page-pad { padding: 16px; }
.hint { font-size: 12px; color: var(--ink-sub); line-height: 1.65; }
.error-text { font-size: 13px; color: var(--err); }
</style>
