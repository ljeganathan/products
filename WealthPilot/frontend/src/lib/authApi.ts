import { api } from './api'

export interface Me {
  auth_enabled: boolean; email: string | null; role: 'OWNER' | 'EDITOR' | 'VIEWER'; scoped: boolean; can_write: boolean; is_owner: boolean
  must_change_password: boolean; family: { id: string; name: string }; visible_members: { id: string; name: string }[]
}
export interface AccessRow {
  id: string; user_id: string; email: string; role: 'OWNER' | 'EDITOR' | 'VIEWER'; scope: 'ALL' | 'LISTED'; member_ids: string[]
  is_active: boolean; last_login_at: string | null; must_change_password: boolean; locked: boolean
}
export const ROLE_TEXT: Record<string, string> = { OWNER: 'Owner: can do everything, including who can sign in', EDITOR: 'Editor: can add and change data', VIEWER: 'Viewer: can only look' }

export const getAuthStatus = async () => (await api.get<{ auth_enabled: boolean; setup_required: boolean }>('/auth/status')).data
export const getMe = async () => (await api.get<Me>('/auth/me')).data
export const login = async (email: string, password: string) => (await api.post('/auth/login', { email, password })).data
export const setup = async (email: string, password: string) => (await api.post('/auth/setup', { email, password })).data
export const logout = async () => (await api.post('/auth/logout')).data
export const changePassword = async (current_password: string, new_password: string) => (await api.post('/auth/change-password', { current_password, new_password })).data

export const getAccess = async () => (await api.get<{ items: AccessRow[] }>('/family/access')).data.items
export const grantAccess = async (b: Record<string, unknown>) => (await api.post('/family/access', b)).data
export const updateAccess = async (id: string, b: Record<string, unknown>) => (await api.patch(`/family/access/${id}`, b)).data
export const resetPassword = async (id: string, new_password: string) => (await api.post(`/family/access/${id}/reset-password`, { new_password })).data
export const removeAccess = async (id: string) => (await api.delete(`/family/access/${id}`)).data
