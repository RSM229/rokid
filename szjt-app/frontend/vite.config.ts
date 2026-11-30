import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import legacy from '@vitejs/plugin-legacy'

// 穗建通 APP 内嵌 WebView 存在 X5 老内核（约 Chrome 66，底线按 Chrome 49 设防），
// 构建产物一旦出现 ES2017+ 语法（async/?./??）会整文件解析失败 -> 白屏无报错。
// 这是《APP端SDK》文档明确的接入红线，勿删以下配置。
export default defineConfig({
  plugins: [
    vue(),
    legacy({
      targets: ['Chrome >= 49'],
      renderLegacyChunks: true
    })
  ],
  build: {
    target: 'es2015',
    cssTarget: 'chrome49'
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    proxy: {
      // 开发期把 /api 转发到本地 FastAPI（backend，端口 8800），规避 CORS
      '/api': {
        target: 'http://127.0.0.1:8800',
        changeOrigin: true
      }
    }
  }
})
