import { api } from './api'

export interface Holding { id: string; member: string; pan_masked: string | null; scheme: string; amc: string; isin: string | null; asset_class: string; folio_masked: string; units: string; status: string; platform: string | null; platform_id: string | null; platform_source: string }
export interface Valued extends Holding {
  nav: string | null; nav_date: string | null; nav_stale: boolean; market_value: string | null; invested: string | null
  gain: string | null; gain_pct: string | null; cost_basis_stale: boolean; category: string | null; member_id: string
}
export interface Slice { name: string; value: string; share_pct: string | null; count: number }
export interface MemberRow { name: string; value: string; invested: string; gain: string; gain_pct: string | null; holdings: number; share_pct: string | null }
export interface Summary {
  as_of: string | null; oldest_nav_date: string | null; holdings_open: number; holdings_priced: number; missing_nav: string[]; stale_nav: string[]
  market_value: string; invested: string; gain: string; gain_pct: string | null; cost_basis_note: string; excluded_from_gain: string[]
  by_asset_class: Slice[]; by_amc: Slice[]; by_member: MemberRow[]
  top_holdings: { scheme: string; member: string; value: string; share_pct: string | null; gain_pct: string | null }[]
}
export interface Overview {
  as_of: string | null
  total: { value: string; invested: string; gain: string; gain_pct: string | null; mutual_funds_pct: string | null; fixed_deposits_pct: string | null }
  mutual_funds: { value: string; invested: string; gain: string; gain_pct: string | null; holdings: number; xirr_pct: string | null }
  fixed_deposits: {
    count: number; principal: string; value: string; interest_so_far: string; avg_effective_rate_pct: string | null; matured_not_closed: number; maturing_90_days: number
    next_maturities: { id: string; name: string; bank: string; member: string; goal: string | null; maturity_date: string; days_to_maturity: number; state: string; value_today: string; maturity_value: string; rate: string }[]
  }
  allocation: { name: string; value: string; share_pct: string | null }[]
  by_member: { name: string; mutual_funds: string; fixed_deposits: string; total: string; share_pct: string | null }[]
}
export interface Job { id: string; kind: string; status: 'RUNNING' | 'SUCCEEDED' | 'FAILED'; started_at: string; finished_at: string | null; progress: { message?: string; done?: number; total?: number }; rows_total: number; rows_inserted: number; rows_unchanged: number; rows_corrected: number; error: string | null }
export interface NavStatus { held_schemes: number; schemes_with_history: number; history_from: string | null; latest_nav_date: string | null; oldest_latest_nav_date: string | null; last_job: Job | null }
export interface Txn { id: string; date: string; type: string; scheme: string; member: string; folio_masked: string; units: string; nav: string | null; amount: string; net_cash_flow: string; description: string; status: string }
export interface Member { id: string; display_name: string; relationship: string | null; pan_masked: string | null; has_pan: boolean }
export interface Platform { id: string; code: string; name: string }

export const getValuation = async (includeExited: boolean) => (await api.get<{ items: Valued[] }>('/portfolio/valuation', { params: { include_exited: includeExited } })).data.items
export const getOverview = async () => (await api.get<Overview>('/portfolio/overview')).data
export const getSummary = async () => (await api.get<Summary>('/portfolio/summary')).data
export const getValueHistory = async () => (await api.get<{ points: { date: string; value: string; invested: string }[]; skipped: number }>('/portfolio/value-history')).data
export const getNavStatus = async () => (await api.get<NavStatus>('/nav/status')).data
export const getNavJobs = async () => (await api.get<{ items: Job[] }>('/nav/jobs')).data.items
export const startNavUpdate = async (v: { kind: 'DAILY' | 'BACKFILL'; deep?: boolean }) => (await api.post<Job>('/nav/update', v)).data
export const getPlatforms = async () => (await api.get<{ items: Platform[] }>('/platforms')).data.items
export const setPlatform = async (holdingId: string, platformId: string | null) => (await api.patch(`/portfolio/holdings/${holdingId}/platform`, { platform_id: platformId })).data
export const getTxns = async (offset: number, memberId: string, txnType: string, platformId = '') =>
  (await api.get<{ total: number; items: Txn[] }>('/portfolio/transactions', { params: { limit: 50, offset, member_id: memberId || undefined, platform_id: platformId || undefined, txn_type: txnType || undefined } })).data
export const getMembers = async () => (await api.get<{ items: Member[] }>('/family/members')).data.items
export const createMember = async (body: { display_name: string; relationship?: string; pan?: string }) => (await api.post<Member>('/family/members', body)).data
export const getMasterStatus = async () => (await api.get<{ schemes: number; last_refreshed?: string | null; [k: string]: unknown }>('/schemes/master/status')).data
export const refreshMaster = async () => (await api.post('/schemes/master/refresh')).data
