<template>
  <div class="page-pad">
    <header class="top">
      <div>
        <div class="hello">{{ user ? user.real_name : '' }}</div>
        <div class="sub">{{ user && user.project_name ? user.project_name : '未加入项目' }}</div>
      </div>
      <button class="mini-btn" @click="goSdk">SDK 能力</button>
    </header>

    <nav class="tabs">
      <button v-for="t in tabs" :key="t.key" class="tab" :class="{ active: status === t.key }" @click="switchTab(t.key)">
        {{ t.label }}
      </button>
    </nav>

    <p v-if="error" class="error-text">{{ error }}</p>
    <p v-if="loading" class="hint">加载中…</p>

    <div v-if="!loading && tasks.length === 0 && !error" class="empty card-flat">
      暂无任务
    </div>

    <article v-for="t in tasks" :key="t.id" class="card-flat task-card" @click="open(t.id)">
      <div class="row1">
        <span class="title">{{ t.title }}</span>
        <span class="status" :class="statusClass(t.status)">{{ t.status }}</span>
      </div>
      <div class="meta">
        <span>{{ t.category }}</span>
        <span v-if="t.priority" class="prio" :class="prioClass(t.priority)">{{ t.priority }}</span>
        <span v-if="t.deadline">截止 {{ fmtTime(t.deadline) }}</span>
      </div>
      <div class="meta sub">派单人：{{ t.assigner_name || '—' }}</div>
    </article>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { getUser } from '../szjt/auth'
import { fetchMyTasks, type TaskItem } from '../api/tasks'

const router = useRouter()
const user = getUser()
const tasks = ref<TaskItem[]>([])
const loading = ref(false)
const error = ref('')
const status = ref('待处理')

const tabs = [
  { key: '待处理', label: '待处理' },
  { key: '进行中', label: '进行中' },
  { key: '', label: '全部' }
]

function switchTab(key: string) {
  status.value = key
  load()
}

function load() {
  loading.value = true
  error.value = ''
  fetchMyTasks(status.value || undefined)
    .then(function (r) { tasks.value = r.tasks })
    .catch(function (err: Error) { error.value = err.message })
    .finally(function () { loading.value = false })
}

function open(id: number) {
  router.push('/task/' + id)
}

function goSdk() {
  router.push('/sdk')
}

function statusClass(s: string): string {
  if (s === '待接单') return 'st-pending'
  if (s === '进行中') return 'st-doing'
  if (s === '已完成') return 'st-done'
  return 'st-other'
}

function prioClass(p: string): string {
  if (p === '紧急') return 'pr-urgent'
  if (p === '高') return 'pr-high'
  return ''
}

function fmtTime(iso?: string | null): string {
  if (!iso) return ''
  try { return (iso || '').replace('T', ' ').slice(5, 16) } catch (e) { return iso }
}

onMounted(load)
</script>

<style scoped>
.top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
.hello { font-size: 20px; font-weight: 700; }
.sub { font-size: 12px; color: var(--ink-sub); }
.mini-btn { border: 1px solid var(--brand-soft); color: var(--brand-soft); background: none; border-radius: 16px; padding: 6px 14px; font-size: 13px; }

.tabs { display: flex; gap: 8px; margin-bottom: 12px; }
.tab { flex: 1; height: 36px; border-radius: 18px; border: 1px solid var(--line); background: var(--card); color: var(--ink-sub); font-size: 14px; }
.tab.active { background: var(--brand); color: #fff; border-color: var(--brand); }

.task-card { margin-bottom: 10px; cursor: pointer; }
.row1 { display: flex; justify-content: space-between; gap: 8px; }
.title { font-size: 15px; font-weight: 600; flex: 1; }
.status { font-size: 12px; white-space: nowrap; }
.st-pending { color: var(--warn); }
.st-doing { color: var(--brand-soft); }
.st-done { color: var(--ok); }
.st-other { color: var(--ink-sub); }

.meta { display: flex; gap: 10px; font-size: 12px; color: var(--ink-sub); margin-top: 6px; }
.pr-urgent { color: var(--err); font-weight: 600; }
.pr-high { color: var(--warn); }
.empty { text-align: center; color: var(--ink-sub); padding: 40px 0; }
</style>
