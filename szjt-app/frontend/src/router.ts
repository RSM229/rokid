import { createRouter, createWebHashHistory } from 'vue-router'
import { getToken } from './szjt/auth'

// hash 路由：服务窗场景对路径部署最友好（静态托管任意子路径均可，无需 nginx try_files）
const routes = [
  { path: '/', name: 'login', component: () => import('./views/Login.vue') },
  { path: '/home', name: 'home', component: () => import('./views/Home.vue'), meta: { requiresAuth: true } },
  { path: '/demo', name: 'demo', component: () => import('./views/SdkPanel.vue'), meta: { requiresAuth: true } },
  { path: '/:pathMatch(.*)*', redirect: '/' }
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes
})

// 登录守卫：无本地登录态一律回登录页
router.beforeEach(function (to, _from, next) {
  if (to.meta && to.meta.requiresAuth && !getToken()) {
    next('/')
  } else {
    next()
  }
})
