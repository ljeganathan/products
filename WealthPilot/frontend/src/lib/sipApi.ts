import { api } from './api'

export interface Sip {
  id: string; holding_id: string; member_id: string; member: string; scheme: string; folio_masked: string; amount: string; day_of_month: number
  start_date: string; end_date: string | null; status: 'ACTIVE' | 'PAUSED' | 'ENDED'; origin: 'INFERRED' | 'MANUAL'; edited: boolean; note: string | null
  instalments_paid: number; instalments_total: number | null; instalments_left: number | null; last_instalment: string | null; days_since_last: number | null
  next_due: string | null; days_to_next: number | null; missed_months: string[]; state: 'ON_TRACK' | 'MISSED' | 'PAUSED' | 'ENDED' | 'COMPLETED'
  may_have_stopped: boolean; platform: string | null; platform_id: string | null; goes_to: { goal_id: string | null; name: string; percent: string; monthly: string }[]
}
export interface SipList { items: Sip[]; totals: { by_goal: { goal_id: string | null; name: string; monthly: string; sips: number }[]; active: number; monthly_outflow: string; with_missed: number; may_have_stopped: number; by_member: { member: string; monthly: string }[] } }
export interface Upcoming { days: number; total: string; items: { date: string; scheme: string; member: string; amount: string; sip_id: string }[] }

export const getSips = async () => (await api.get<SipList>('/sip')).data
export const getUpcoming = async (days = 45) => (await api.get<Upcoming>('/sip/upcoming', { params: { days } })).data
export const refreshSips = async () => (await api.post<{ created: number; updated: number; left_alone_because_edited: number; too_few_instalments: number }>('/sip/refresh')).data
export const createSip = async (b: Record<string, unknown>) => (await api.post('/sip', b)).data
export const updateSip = async (id: string, b: Record<string, unknown>) => (await api.patch(`/sip/${id}`, b)).data
