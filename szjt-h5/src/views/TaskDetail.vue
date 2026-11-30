<template>
  <div class="page-pad">
    <header class="top">
      <button class="back" @click="back">‹ 返回</button>
      <span class="status" :class="statusClass(task ? task.status : '')">{{ task ? task.status : '' }}</span>
    </header>

    <p v-if="loading" class="hint">加载中…</p>
    <p v-if="error" class="error-text">{{ error }}</p>

    <template v-if="task">
      <div class="card-flat">
        <div class="t-title">{{ task.title }}</div>
        <div class="meta">
          <span>{{ task.category }}</span>
          <span class="prio" :class="prioClass(task.priority)">{{ task.priority }}</span>
        </div>
        <div class="kv"><span>派单人</span><b>{{ task.assigner_name || '—' }}</b></div>
        <div v-if="task.deadline" class="kv"><span>截止</span><b>{{ fmtTime(task.deadline) }}</b></div>
        <div v-if="task.location" class="kv"><span>地点</span><b>{{ task.location }}</b></div>
        <div v-if="task.section" class="kv"><span>区域</span><b>{{ task.section }}</b></div>
      </div>

      <div v-if="task.description" class="card-flat desc">
        <div class="sec-title">任务说明</div>
        <p class="desc-text">{{ task.description }}</p>
      </div>

      <!-- 待办闭环动作区：穗建通待办中心点进来 → 接单 → 干活 → 完成 -->
      <div class="card-flat actions">
        <template v-if="task.status === '待接单'">
          <button class="btn-flat" :disabled="busy" @click="respond('accept')">接单</button>
          <button class="btn-flat-ghost reject" :disabled="busy" @click="respond('reject', true)">拒单</button>
          <p v-if="rejecting" class="hint">
            <input v-model="rejectReason" class="field" placeholder="拒单原因（必填）" />
          </p>
        </template>
        <template v-else-if="task.status === '已接单'">
          <button class="btn-flat" :disabled="busy" @click="start">开始执行</button>
        </template>
        <template v-else-if="task.status === '进行中'">
          <input v-model="remark" class="field" placeholder="完成备注（回执，可选）" />
          <button class="btn-flat" :disabled="busy" @click="complete">完成任务</button>
          <p class="hint">完成后穗建通待办中心同步关闭该条待办。</p>
        </template>
        <template v-else>
          <p class="hint">
            {{ task.status }}
            <template v-if="task.completion_remark">· 回执：{{ task.completion_remark }}</template>
          </p>
        </template>
        <p v-if="actionError" class="error-text">{{ actionError }}</p>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { acceptTask, completeTask, fetchMyTasks, startTask, type TaskItem } from '../api/tasks'

const route = useRoute()
const router = useRouter()
const task = ref<TaskItem | null>(null)
const loading = ref(false)
const error = ref('')
const busy = ref(false)
const actionError = ref('')
const rejecting = ref(false)
const rejectReason = ref('')
const remark = ref('')

const taskId = computed(function () { return Number(route.params.id) })

function load() {
  loading.value = true
  error.value = ''
  fetchMyTasks()
    .then(function (r) {
      var found = r.tasks.filter(function (t) { return t.id === taskId.value })
      task.value = found.length ? found[0] : null
      if (!found.length) error.value = '任务不存在或不属于你'
    })
    .catch(function (err: Error) { error.value = err.message })
    .finally(function () { loading.value = false })
}

function respond(action: 'accept' | 'reject', withReason?: boolean) {
  if (action === 'reject' && withReason && !rejecting.value) {
    rejecting.value = true  // 第一次点拒单：展开原因输入
    return
  }
  if (action === 'reject' && !rejectReason.value.trim()) {
    actionError.value = '拒单需填写原因'
    return
  }
  busy.value = true
  actionError.value = ''
  acceptTask(taskId.value, action, action === 'reject' ? rejectReason.value : undefined)
    .then(function () { load() })
    .catch(function (err: Error) { actionError.value = err.message })
    .finally(function () { busy.value = false })
}

function start() {
  busy.value = true
  actionError.value = ''
  startTask(taskId.value)
    .then(function () { load() })
    .catch(function (err: Error) { actionError.value = err.message })
    .finally(function () { busy.value = false })
}

function complete() {
  busy.value = true
  actionError.value = ''
  completeTask(taskId.value, remark.value || undefined)
    .then(function () { load() })
    .catch(function (err: Error) { actionError.value = err.message })
    .finally(function () { busy.value = false })
}

function back() { router.replace('/') }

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
  try { return (iso || '').replace('T', ' ').slice(0, 16) } catch (e) { return iso }
}

onMounted(load)
</script>

<style scoped>
.top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
.back { border: none; background: none; color: var(--brand-soft); font-size: 15px; padding: 0; }
.status { font-size: 13px; }
.st-pending { color: var(--warn); }
.st-doing { color: var(--brand-soft); }
.st-done { color: var(--ok); }
.st-other { color: var(--ink-sub); }

.t-title { font-size: 18px; font-weight: 700; }
.meta { display: flex; gap: 10px; font-size: 12px; color: var(--ink-sub); margin-top: 6px; }
.pr-urgent { color: var(--err); font-weight: 600; }
.pr-high { color: var(--warn); }

.kv { display: flex; justify-content: space-between; font-size: 14px; margin-top: 8px; color: var(--ink-sub); }
.kv b { color: var(--ink); font-weight: 500; }

.desc, .actions { margin-top: 12px; }
.sec-title { font-size: 13px; color: var(--ink-sub); margin-bottom: 6px; }
.desc-text { margin: 0; font-size: 14px; white-space: pre-wrap; }

.field { width: 100%; height: 40px; border: 1px solid var(--line); border-radius: 8px; padding: 0 10px; font-size: 14px; margin-bottom: 10px; }
.reject { margin-top: 10px; }
.actions .hint { margin: 10px 0 0; }
</style>
