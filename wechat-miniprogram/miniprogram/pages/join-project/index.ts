import {
  joinProjectByInvite,
  listJoinableProjects,
  applyJoinProject,
  listMyJoinRequests,
  cancelJoinRequest,
} from '../../services/auth'
import type { JoinableProject, JoinRequestItem } from '../../services/auth'
import { DEFAULT_ROLE, ROLE_KEYS, ROLE_LABELS, roleLabel } from '../../utils/role'
import { themed } from '../../utils/theme'

interface DisplayJoinRequest extends JoinRequestItem {
  status_label?: string
  created_at_text?: string
  role_label?: string
}

const STATUS_LABELS: Record<string, string> = {
  pending: '待审批',
  approved: '已通过',
  rejected: '已驳回',
}

function displayTime(value?: string): string {
  const text = (value || '').trim()
  return text ? text.replace('T', ' ').slice(0, 16) : ''
}

Page(themed({
  data: {
    tab: 'apply' as 'apply' | 'invite',
    tabs: [
      { key: 'apply', label: '自助申请' },
      { key: 'invite', label: '邀请码加入' },
    ],
    // ---- 邀请码加入（原有流程）----
    code: '',
    loading: false,
    error: '',
    result: null as {
      project_name?: string
      role_label?: string
    } | null,
    // ---- 自助申请 ----
    projects: [] as JoinableProject[],
    projectLabels: [] as string[],
    projectIndex: 0,
    selectedProjectId: 0,
    roleKeys: ROLE_KEYS,
    roleOptions: ROLE_KEYS.map((key) => ROLE_LABELS[key] || key),
    roleIndex: Math.max(0, ROLE_KEYS.indexOf(DEFAULT_ROLE)),
    message: '',
    applyLoading: false,
    applyError: '',
    applyNotice: '',
    myRequests: [] as DisplayJoinRequest[],
    cancelingId: 0,
  },

  onShow() {
    // 首次进入与从其他页面切回都刷新进度（例如管理员刚审批完）
    if (this.data.tab === 'apply') void this.loadApplyData()
  },

  onPullDownRefresh() {
    void this.loadApplyData().finally(() => wx.stopPullDownRefresh())
  },

  switchTab(event: WechatMiniprogram.TouchEvent) {
    const tab = String(event.currentTarget.dataset.tab || 'apply') as 'apply' | 'invite'
    if (tab === this.data.tab) return
    this.setData({ tab, error: '', applyError: '', applyNotice: '' })
    if (tab === 'apply') void this.loadApplyData()
  },

  onInput(event: WechatMiniprogram.Input) {
    const field = event.currentTarget.dataset.field as string
    this.setData({ [field]: event.detail.value, error: '', applyError: '', applyNotice: '' })
  },

  onProjectChange(event: WechatMiniprogram.PickerChange) {
    const index = Number(event.detail.value)
    const project = this.data.projects[index]
    this.setData({
      projectIndex: index,
      selectedProjectId: project ? project.id : 0,
      applyError: '',
    })
  },

  onRoleChange(event: WechatMiniprogram.PickerChange) {
    this.setData({ roleIndex: Number(event.detail.value), applyError: '' })
  },

  async loadApplyData() {
    try {
      const [projectResult, requestResult] = await Promise.all([
        listJoinableProjects(),
        listMyJoinRequests(),
      ])
      const projects = (projectResult.items || []).filter(
        (item) => !item.already_member && !item.pending,
      )
      const projectLabels = projects.map((item) =>
        item.engineering_code ? `${item.name}（${item.engineering_code}）` : item.name,
      )
      const myRequests: DisplayJoinRequest[] = (requestResult.items || []).map((item) => ({
        ...item,
        role_label: item.role_label || roleLabel(item.role),
        status_label: STATUS_LABELS[item.status] || item.status,
        created_at_text: displayTime(item.created_at),
      }))
      const stillAvailable = projects.some((item) => item.id === this.data.selectedProjectId)
      this.setData({
        projects,
        projectLabels,
        projectIndex: stillAvailable
          ? projects.findIndex((item) => item.id === this.data.selectedProjectId)
          : 0,
        selectedProjectId: stillAvailable ? this.data.selectedProjectId : (projects[0]?.id || 0),
        myRequests,
      })
    } catch (error) {
      this.setData({ applyError: (error as Error).message || '加载可申请项目失败' })
    }
  },

  async submitApply() {
    if (this.data.applyLoading) return
    if (!this.data.selectedProjectId) {
      return this.setData({ applyError: '请选择要加入的项目' })
    }
    const role = this.data.roleKeys[this.data.roleIndex] || DEFAULT_ROLE
    this.setData({ applyLoading: true, applyError: '', applyNotice: '' })
    try {
      const result = await applyJoinProject({
        project_id: this.data.selectedProjectId,
        role,
        message: (this.data.message || '').trim() || null,
      })
      this.setData({
        applyLoading: false,
        message: '',
        applyNotice: `${result.detail || '申请已提交'}（${result.project_name || ''} · ${result.role_label || roleLabel(role)}）`,
      })
      wx.showToast({ title: '申请已提交', icon: 'success' })
      await this.loadApplyData()
    } catch (error) {
      this.setData({ applyLoading: false, applyError: (error as Error).message || '提交申请失败' })
    }
  },

  async cancelApply(event: WechatMiniprogram.TouchEvent) {
    const id = Number(event.currentTarget.dataset.id || 0)
    if (!id || this.data.cancelingId) return
    const confirm = await wx.showModal({
      title: '撤回申请',
      content: '撤回后需要重新提交才能再次审核。',
      confirmText: '确认撤回',
    })
    if (!confirm.confirm) return
    this.setData({ cancelingId: id })
    try {
      const result = await cancelJoinRequest(id)
      wx.showToast({ title: result.detail || '已撤回', icon: 'success' })
      await this.loadApplyData()
    } catch (error) {
      wx.showToast({ title: (error as Error).message || '撤回失败', icon: 'none' })
    } finally {
      this.setData({ cancelingId: 0 })
    }
  },

  async submitInvite() {
    if (this.data.loading) return
    const code = (this.data.code || '').trim()
    if (!code) {
      return this.setData({ error: '请输入项目负责人发放的项目邀请码' })
    }
    this.setData({ loading: true, error: '' })
    try {
      const res = await joinProjectByInvite(code)
      this.setData({
        loading: false,
        result: { project_name: res.project_name, role_label: res.role_label },
      })
      wx.showModal({
        title: '已加入项目',
        content: `你已加入项目「${res.project_name || ''}」，岗位：${res.role_label || res.role}。`,
        showCancel: false,
        confirmText: '进入工作台',
        success: () => {
          wx.reLaunch({ url: '/pages/agent/index' })
        },
      })
    } catch (error) {
      this.setData({ error: (error as Error).message, loading: false })
    }
  },
}))
