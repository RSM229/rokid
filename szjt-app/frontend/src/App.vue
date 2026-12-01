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
  --brand: #1f6f43;      /* 穗建通平台主色调（住建绿） */
  --brand-dark: #175734;
  --bg: #f4f6f5;
  --card: #ffffff;
  --text: #1c241f;
  --text-sub: #6b766f;
  --line: #e3e8e4;
  --ok: #0f9960;
  --warn: #c8862a;
  --err: #c0392b;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
html, body { margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
  background: var(--bg);
  color: var(--text);
  font-size: 15px;
  line-height: 1.55;
}
.app { min-height: 100vh; max-width: 560px; margin: 0 auto; }
button { font-family: inherit; }
</style>
