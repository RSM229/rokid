<template>
  <div class="join-project">
    <div class="page-header">
      <div>
        <h2>申请加入项目</h2>
        <p>选择目标项目并填写期望岗位，提交后由公司级管理员审核；批准前不会获得任何项目权限。</p>
      </div>
    </div>

    <el-row :gutter="16">
      <el-col :xs="24" :md="11">
        <el-card shadow="never">
          <template #header>
            <span class="block-title">提交申请</span>
          </template>
          <el-form :model="form" label-width="96px">
            <el-form-item label="目标项目" required>
              <el-select
                v-model="form.project_id"
                filterable
                clearable
                placeholder="请选择要加入的项目"
                style="width: 100%"
                :loading="loading"
              >
                <el-option
                  v-for="p in projects"
                  :key="p.id"
                  :label="projectOptionLabel(p)"
                  :value="p.id"
                  :disabled="p.already_member || p.pending"
                />
              </el-select>
              <span v-if="!projects.length && !loading" class="form-hint">
                暂无可申请项目（仅进行中的项目可申请）
              </span>
            </el-form-item>
            <el-form-item label="期望岗位" required>
              <el-select v-model="form.role" filterable style="width: 100%">
                <el-option
                  v-for="opt in roleOptions"
                  :key="opt.value"
                  :label="opt.label"
                  :value="opt.value"
                />
              </el-select>
              <span class="form-hint">管理员只决定通过或驳回，审批通过后该岗位即为本项目主岗。</span>
            </el-form-item>
            <el-form-item label="申请说明">
              <el-input
                v-model="form.message"
                type="textarea"
                :rows="3"
                maxlength="256"
                show-word-limit
                placeholder="可简要说明专业方向、到场时间等（选填）"
              />
            </el-form-item>
            <el-alert
              type="info"
              :closable="false"
              show-icon
              title="申请不等于入项"
              description="提交后可在右侧查看进度；已加入或有待审批申请的项目不能重复提交。也可以继续使用负责人发放的项目邀请码直接加入。"
              style="margin-bottom: 16px"
            />
            <el-button type="primary" :loading="submitting" @click="submit">提交申请</el-button>
          </el-form>
        </el-card>
      </el-col>

      <el-col :xs="24" :md="13">
        <el-card shadow="never">
          <template #header>
            <div class="card-head">
              <span class="block-title">我的申请</span>
              <el-button link type="primary" :loading="loading" @click="load">刷新</el-button>
            </div>
          </template>
          <el-table :data="myRequests" v-loading="loading" stripe size="small">
            <el-table-column label="项目" min-width="130">
              <template #default="{ row }">{{ row.project_name || `项目 #${row.project_id}` }}</template>
            </el-table-column>
            <el-table-column label="期望岗位" min-width="130">
              <template #default="{ row }">{{ row.role_label || roleLabel(row.role) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }">
                <el-tag :type="statusTagType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="提交时间" min-width="150">
              <template #default="{ row }">{{ displayTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="备注" min-width="150" show-overflow-tooltip>
              <template #default="{ row }">
                <span v-if="row.status === 'rejected' && row.reject_reason" class="text-danger">
                  驳回：{{ row.reject_reason }}
                </span>
                <span v-else-if="row.message">{{ row.message }}</span>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="90" fixed="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.status === 'pending'"
                  link
                  type="danger"
                  @click="cancel(row)"
                >
                  撤回
                </el-button>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-if="!loading && !myRequests.length" description="还没有提交过加入申请" />
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { authApi } from '@/api'
import { PROJECT_ROLE_OPTIONS, roleLabel } from '@/constants/role'

const roleOptions = PROJECT_ROLE_OPTIONS
const projects = ref<any[]>([])
const myRequests = ref<any[]>([])
const loading = ref(false)
const submitting = ref(false)
const form = reactive({
  project_id: undefined as number | undefined,
  role: 'inspector',
  message: '',
})

const STATUS_LABELS: Record<string, string> = {
  pending: '待审批',
  approved: '已通过',
  rejected: '已驳回',
}

function statusLabel(status?: string) {
  return STATUS_LABELS[status || ''] || status || '—'
}

function statusTagType(status?: string) {
  if (status === 'pending') return 'warning'
  if (status === 'rejected') return 'danger'
  return 'success'
}

function displayTime(value?: string) {
  return (value || '').replace('T', ' ').slice(0, 16) || '—'
}

function projectOptionLabel(project: any) {
  if (project.already_member) return `${project.name}（已加入）`
  if (project.pending) return `${project.name}（待审批）`
  return project.engineering_code ? `${project.name}（${project.engineering_code}）` : project.name
}

async function load() {
  loading.value = true
  try {
    const [projectResult, requestResult] = await Promise.all([
      authApi.joinableProjects() as Promise<any>,
      authApi.myJoinRequests() as Promise<any>,
    ])
    projects.value = projectResult?.items || []
    myRequests.value = requestResult?.items || []
    const available = projects.value.find((p) => !p.already_member && !p.pending)
    if (!available) form.project_id = undefined
    else if (!projects.value.some((p) => p.id === form.project_id && !p.already_member && !p.pending)) {
      form.project_id = available.id
    }
  } catch (error: any) {
    ElMessage.error(error.response?.data?.detail || '加载项目列表失败')
  } finally {
    loading.value = false
  }
}

async function submit() {
  if (!form.project_id) return ElMessage.warning('请选择目标项目')
  if (!form.role) return ElMessage.warning('请选择期望岗位')
  submitting.value = true
  try {
    const result: any = await authApi.applyJoinProject({
      project_id: form.project_id,
      role: form.role,
      message: form.message.trim() || null,
    })
    ElMessage.success(result?.detail || '申请已提交，请等待管理员审核')
    form.message = ''
    await load()
  } catch (error: any) {
    ElMessage.error(error.response?.data?.detail || '提交申请失败')
  } finally {
    submitting.value = false
  }
}

async function cancel(row: any) {
  try {
    await ElMessageBox.confirm(`撤回「${row.project_name || ''}」的加入申请？`, '撤回申请', {
      type: 'warning',
      confirmButtonText: '确认撤回',
      cancelButtonText: '返回',
    })
  } catch {
    return
  }
  try {
    const result: any = await authApi.cancelJoinRequest(row.id)
    ElMessage.success(result?.detail || '已撤回申请')
    await load()
  } catch (error: any) {
    ElMessage.error(error.response?.data?.detail || '撤回失败')
  }
}

onMounted(load)
</script>

<style scoped>
.page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 16px;
}

.page-header h2 {
  margin: 0 0 6px;
  font-size: 20px;
}

.page-header p {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.block-title {
  font-weight: 600;
}

.form-hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.text-danger {
  color: var(--el-color-danger);
}

.muted {
  color: var(--el-text-color-secondary);
}
</style>
