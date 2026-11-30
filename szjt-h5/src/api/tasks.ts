/**
 * 任务 API（薄服务窗：只做待办闭环需要的最小集）。
 */
import { request } from './client'

export interface TaskItem {
  id: number
  title: string
  description?: string | null
  status: string
  priority: string
  category: string
  assigner_id: number
  assigner_name?: string
  deadline?: string | null
  location?: string | null
  section?: string | null
  created_at?: string | null
  accepted_at?: string | null
  completed_at?: string | null
  completion_remark?: string | null
}

export interface MyTasksResp {
  total: number
  tasks: TaskItem[]
}

export function fetchMyTasks(status?: string): Promise<MyTasksResp> {
  var q = status ? ('?status=' + encodeURIComponent(status)) : ''
  return request<MyTasksResp>('/task/my-tasks' + q)
}

export function acceptTask(taskId: number, action: 'accept' | 'reject', rejectReason?: string): Promise<{ detail: string }> {
  return request<{ detail: string }>('/task/' + taskId + '/respond', {
    method: 'POST',
    data: { action: action, reject_reason: rejectReason || null }
  })
}

export function startTask(taskId: number): Promise<{ detail: string }> {
  return request<{ detail: string }>('/task/' + taskId + '/start', { method: 'POST' })
}

export function completeTask(taskId: number, completionRemark?: string): Promise<{ detail: string }> {
  return request<{ detail: string }>('/task/' + taskId + '/complete', {
    method: 'POST',
    data: { completion_remark: completionRemark || null }
  })
}
