import { request } from '../../services/request'

interface Member {
  id: number
  real_name?: string
  role?: string
}

Page({
  data: {
    recordId: 0,
    requirement: '',
    deadline: '',
    keyword: '',
    members: [] as Member[],
    filtered: [] as Member[],
    selectedId: 0,
    submitting: false,
    loading: true,
  },

  onLoad(options: Record<string, string | undefined>) {
    this.setData({ recordId: Number(options?.id || 0) })
    void this.loadMembers()
  },

  async loadMembers() {
    try {
      const rows = await request<Member[]>('/collaboration/members')
      this.setData({ members: rows || [], loading: false }, () => this.applyFilter())
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: (error as Error).message || '成员加载失败', icon: 'none' })
    }
  },

  applyFilter() {
    const keyword = this.data.keyword.trim().toLowerCase()
    const filtered = keyword
      ? this.data.members.filter((m) =>
          `${m.real_name || ''} ${m.role || ''}`.toLowerCase().includes(keyword))
      : this.data.members
    this.setData({ filtered })
  },

  onRequirement(event: WechatMiniprogram.Input) {
    this.setData({ requirement: String(event.detail.value || '') })
  },

  onDeadline(event: WechatMiniprogram.Input) {
    this.setData({ deadline: String(event.detail.value || '') })
  },

  onKeyword(event: WechatMiniprogram.Input) {
    this.setData({ keyword: String(event.detail.value || '') }, () => this.applyFilter())
  },

  selectMember(event: WechatMiniprogram.TouchEvent) {
    this.setData({ selectedId: Number(event.currentTarget.dataset.id || 0) })
  },

  async submit() {
    const { recordId, requirement, selectedId, deadline, submitting } = this.data
    if (submitting) return
    if (!recordId) {
      wx.showToast({ title: '记录不存在', icon: 'none' })
      return
    }
    if (!requirement.trim()) {
      wx.showToast({ title: '请填写整改要求', icon: 'none' })
      return
    }
    if (!selectedId) {
      wx.showToast({ title: '请选择整改责任人', icon: 'none' })
      return
    }
    if (deadline && !/^\d{4}-\d{2}-\d{2}$/.test(deadline)) {
      wx.showToast({ title: '期限格式应为 YYYY-MM-DD', icon: 'none' })
      return
    }
    this.setData({ submitting: true })
    try {
      await request(`/work-record/${recordId}/rectification`, {
        method: 'POST',
        data: {
          requirement: requirement.trim(),
          assignee_id: selectedId,
          deadline: deadline.trim(),
        },
      })
      wx.showToast({ title: '已发起整改', icon: 'success' })
      setTimeout(() => wx.navigateBack(), 600)
    } catch (error) {
      wx.showModal({ title: '发起整改失败', content: (error as Error).message, showCancel: false })
    } finally {
      this.setData({ submitting: false })
    }
  },
})
