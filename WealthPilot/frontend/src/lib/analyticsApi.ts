import { api } from './api'

export interface Returns {
  as_of: string; first_investment: string | null; holding_days: number; invested: string; withdrawn: string; current_value: string
  gain: string; gain_pct: string | null; realised_gain: string; unrealised_gain: string; xirr_pct: string | null; xirr_reason: string | null
  annualised: boolean; avg_gain_per_month: string | null; avg_gain_per_day: string | null; warnings: string[]
}
export interface FdCompare {
  as_of: string; fd_rate_pct: string; compounding: string; fd_effective_rate_pct: string; deposits: string; withdrawals: string; net_invested: string
  mf_value: string; mf_gain: string; mf_xirr_pct: string | null; fd_value: string; fd_gain: string; excess_over_fd: string; beat_fd: boolean
  series: { date: string; mf_value: string; fd_value: string }[]; notes: string[]
}
export interface FundRow {
  holding_id: string; scheme: string; member: string; member_id: string; platform_id: string | null; open: boolean; invested: string; withdrawn: string; value: string; gain: string; gain_pct: string | null
  xirr_pct: string | null; xirr_reason: string | null; fifo_cost: string | null; reported_cost: string | null; cost_diff: string | null; cost_flag: boolean
  lot_errors: string[]; realised_gain: string; first_date: string
}
export interface Trailing { scheme: string; option: string; nav_date: string | null; periods: Record<string, { pct: string | null; reason?: string; annualised?: boolean }> }
export interface Concentration { hhi: string | null; top1_pct?: string; top5_pct?: string; effective_funds?: string; schemes: { name: string; share_pct: string; value: string }[]; amcs: { name: string; share_pct: string; value: string }[]; flags: string[] }
export interface Realised { by_fy: { fy: string; proceeds: string; cost: string; gain: string }[]; rows: { date: string; scheme: string; units: string; proceeds: string; cost: string; gain: string }[]; note: string }

const scopeParams = (scope: string, id?: string) => ({ scope: id ? scope : 'family', id: id || undefined })
export const getReturns = async (scope: string, id?: string) => (await api.get<Returns>('/analytics/returns-summary', { params: scopeParams(scope, id) })).data
export const getFd = async (rate: string, compounding: string, scope: string, id?: string) => (await api.get<FdCompare>('/analytics/fd-comparison', { params: { ...scopeParams(scope, id), fd_rate: rate, compounding } })).data
export const getFunds = async () => (await api.get<{ items: FundRow[] }>('/analytics/holdings')).data.items
export const getTrailing = async () => (await api.get<{ items: Trailing[] }>('/analytics/trailing')).data.items
export const getConcentration = async () => (await api.get<Concentration>('/analytics/concentration')).data
export const getRealised = async () => (await api.get<Realised>('/analytics/realised')).data
