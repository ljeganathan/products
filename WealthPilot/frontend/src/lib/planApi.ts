import { api } from './api'

export interface FixedDeposit {
  id: string; bank: string; label: string | null; member_id: string; member?: string; goal_id: string | null; goal_name: string | null
  principal: string; interest_rate: string; compounding: string; start_date: string; maturity_date: string; maturity_amount_stated: string | null
  effective_rate: string; value_today: string; interest_so_far: string; maturity_value: string; interest_at_maturity: string
  days_to_maturity: number; state: 'ACTIVE' | 'MATURED' | 'CLOSED'; status: string; closed_on: string | null; closed_amount: string | null; notes: string | null; source?: 'MANUAL' | 'IMPORT'; account_last4?: string | null
}
export interface FDList { items: FixedDeposit[]; totals: { count: number; principal: string; value_today: string; interest_so_far: string; maturing_90_days: number; matured_not_closed: number } }
export const COMPOUNDING: Record<string, string> = { monthly: 'Monthly', quarterly: 'Quarterly', half_yearly: 'Half-yearly', annual: 'Yearly' }

export const getFDs = async (includeClosed: boolean) => (await api.get<FDList>('/fixed-deposits', { params: { include_closed: includeClosed } })).data
export const createFD = async (b: Record<string, unknown>) => (await api.post<FixedDeposit>('/fixed-deposits', b)).data
export const updateFD = async (id: string, b: Record<string, unknown>) => (await api.patch<FixedDeposit>(`/fixed-deposits/${id}`, b)).data
export const closeFD = async (id: string, b: Record<string, unknown>) => (await api.post<FixedDeposit>(`/fixed-deposits/${id}/close`, b)).data

export type Scenario = 'CONSERVATIVE' | 'BASE' | 'OPTIMISTIC'
export const SCENARIOS: Scenario[] = ['CONSERVATIVE', 'BASE', 'OPTIMISTIC']
export interface ScenarioResult {
  months: number; future_target: string; projected_corpus: string; fv_current: string; fv_sip: string; wealth_gap: string; surplus: string
  required_sip: string; extra_monthly: string; progress_today_pct: string; progress_projected_pct: string; status: 'ON_TRACK' | 'NEEDS_ATTENTION' | 'OFF_TRACK'
}
export interface GoalProjection {
  goal_id: string; name: string; category: string; target_amount_today: string; target_date: string; months_left: number; overdue: boolean
  allocated_value: string; of_which_fixed_deposits: string; monthly_sip: string; step_up_pct: string; sip_is_what_if: boolean; missing_nav: number
  scenarios: Record<Scenario, ScenarioResult>; assumptions: Record<Scenario, { return: string; inflation: string; inflation_mode: string }>
  history?: { as_of: string; wealth_gap: string; projected_corpus: string }[]
}
export interface ProjectionSummary {
  as_of: string; goals: GoalProjection[]; count: number; by_status: Record<string, number>; label: string
  totals: { future_target: string; projected_corpus: string; wealth_gap: string; extra_monthly: string; planned_monthly_sip: string }
}
export interface ScenarioSettings { scenarios: Record<Scenario, { return: string; inflation_offset: string }>; is_default: boolean; note: string }

export const getProjections = async () => (await api.get<ProjectionSummary>('/projections')).data
export const getGoalProjection = async (id: string, monthlySip?: string) =>
  (await api.get<GoalProjection>(`/goals/${id}/projection`, { params: monthlySip ? { monthly_sip: monthlySip } : {} })).data
export const getScenarioSettings = async () => (await api.get<ScenarioSettings>('/projections/settings')).data
export const putScenarioSettings = async (scenarios: ScenarioSettings['scenarios']) => (await api.put<ScenarioSettings>('/projections/settings', { scenarios })).data
export const saveSnapshot = async () => (await api.post<{ saved: number; skipped_identical: number }>('/projections/snapshot')).data

export interface CalcResult {
  mode: string; months: number; label: string; difference?: string; needed_monthly_sip?: string
  primary: { invested: string; maturity_value: string; gain: string; gain_pct: string; effective_rate: string; in_todays_money?: string }
  compare?: { invested: string; maturity_value: string; gain: string; gain_pct: string; effective_rate: string; in_todays_money?: string }
  path: { year: number; invested: string; value: string }[]; compare_path?: { year: number; value: string }[]
}
export const runCalculator = async (b: Record<string, unknown>) => (await api.post<CalcResult>('/tools/calculator', b)).data
