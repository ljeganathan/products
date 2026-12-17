import { api } from './api'

export interface GoalFund { holding_id: string; scheme: string; member: string; units: string; share_of_holding_pct: string | null; nav: string | null; value: string | null; pending_decision: boolean }
export interface Goal {
  id: string; name: string; kind: 'TARGET' | 'OPEN'; category: string; priority: number; status: 'ACTIVE' | 'ACHIEVED' | 'ARCHIVED'; notes: string | null; owner_member_id: string | null
  target: { amount_today: string | null; date: string | null; inflation_mode: string | null; inflation_rate: string | null; planned_monthly_sip?: string | null }
  allocated_value: string; funds: GoalFund[] | null; missing_nav: number; progress_pct: string | null; days_left: number | null; overdue: boolean; has_pending_decision: boolean
  invested: string | null; gain: string | null; gain_pct: string | null; funds_without_cost: number; portfolio_share_pct: string | null
  xirr_pct: string | null; first_investment: string | null; holder_names: string[]; member_ids: string[]; platform_ids: string[]
  planned_mix: Record<string, string> | null; mix: { asset_class: string; actual_pct: string; planned_pct: string | null; drift_pct: string | null; value: string }[]
  fixed_deposits?: { id: string; bank: string; label: string | null; value_today: string; principal: string; interest_rate: string; maturity_date: string; state: string }[]
  members?: { member_id: string; name: string; role: string }[]
  target_history?: { amount_today: string; date: string | null; from: string; current: boolean }[]
}
export interface GoalsSummary { goals: number; active: number; dated: number; open: number; target_today: string; allocated_value: string; needs_decision: number }
export interface Bucket { goal_id: string; name: string; status: string; units: string; percent: string | null }
export interface HoldingSplit {
  holding_id: string; units: string; goals: Bucket[]; general: { units: string; percent: string | null }; pending: { units: string; note: string } | null
  balanced: boolean; split_rule: Record<string, string> | null; history?: HistoryItem[]
}
export interface HoldingRow { holding_id: string; scheme: string; folio_masked: string; units: string; in_goals: string; general: string; pending: string }
export interface HistoryItem { seq: number; at: string; event: string; scheme: string | null; from: string | null; to: string | null; units: string; policy_version: number | null; reason: string | null; reversal: boolean }
export interface Policy { rule: string; params: Record<string, unknown>; version: number; options: { rule: string; label: string; detail: string }[] }

export const CATEGORIES = ['EDUCATION', 'RETIREMENT', 'HOME', 'MARRIAGE', 'EMERGENCY', 'OTHER'] as const
export const GENERAL = 'GENERAL'

export const getGoals = async () => (await api.get<{ items: Goal[]; summary: GoalsSummary }>('/goals')).data
export const getGoal = async (id: string) => (await api.get<Goal>(`/goals/${id}`)).data
export const getGoalHistory = async (id: string) => (await api.get<{ items: HistoryItem[] }>(`/goals/${id}/history`)).data.items
export const createGoal = async (body: Record<string, unknown>) => (await api.post<Goal>('/goals', body)).data
export const updateGoal = async (id: string, body: Record<string, unknown>) => (await api.put<Goal>(`/goals/${id}`, body)).data
export const archiveGoal = async (id: string) => (await api.delete(`/goals/${id}`)).data

export const getHoldingRows = async () => (await api.get<{ items: HoldingRow[] }>('/allocations/holdings')).data.items
export const getHoldingSplit = async (id: string) => (await api.get<HoldingSplit>(`/allocations/holdings/${id}`)).data
export const getPending = async () => (await api.get<{ items: { holding_id: string; scheme: string; units: string; since: string; split: HoldingSplit }[] }>('/allocations/pending')).data.items
export const getPolicy = async () => (await api.get<Policy>('/allocation-policies')).data
export const setPolicy = async (rule: string) => (await api.put('/allocation-policies', { rule, params: {} })).data

/** Move units between buckets. Allocation: General -> goal. Transfer: goal -> goal. Release: goal -> General. */
export const moveUnits = async (v: { holding_id: string; from: string; to: string; units?: string; percent?: string }) => {
  const body = { holding_id: v.holding_id, units: v.units, percent: v.percent }
  if (v.from === GENERAL) return (await api.post(`/goals/${v.to}/allocations`, { ...body, source: GENERAL })).data
  return (await api.post(`/goals/${v.from}/transfers`, { ...body, to_goal_id: v.to })).data
}
export const saveSplitRule = async (holdingId: string, rule: { bucket: string; goal_id?: string; percent: string }[] | null) =>
  (await api.put(`/allocations/holdings/${holdingId}/split-rule`, { rule })).data
export const resplit = async (holdingId: string) => (await api.post(`/allocations/holdings/${holdingId}/resplit`)).data
export const resolvePending = async (holdingId: string, distribution: { bucket: string; goal_id?: string; units: string }[]) =>
  (await api.post(`/allocations/pending/${holdingId}/resolve`, { distribution })).data
