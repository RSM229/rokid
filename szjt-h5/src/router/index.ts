import { createRouter, createWebHistory } from 'vue-router'
import { getToken } from '../szjt/auth'

const routes = [
  { path: '/', name: 'Home', component: () => import('../views/Home.vue'), meta: { requireAuth: true } },
  { path: '/login', name: 'Login', component: () => import('../views/Login.vue') },
  { path: '/task/:id', name: 'TaskDetail', component: () => import('../views/TaskDetail.vue'), meta: { requireAuth: true } },
  { path: '/sdk', name: 'SdkPanel', component: () => import('../views/SdkPanel.vue'), meta: { requireAuth: true } },
  { path: '/:pathMatch(.*)*', redirect: '/' }
]

export const router = createRouter({
  history: createWebHistory('/szjt/'),
  routes
})

router.beforeEach(function (to, _from, next) {
  if (to.meta.requireAuth && !getToken()) {
    next({ name: 'Login', query: { redirect: to.fullPath } })
    return
  }
  next()
})
