import { api } from './api'

export interface Candidate {
  scheme_id: string; display_name: string; score: number; amfi_code?: string; isin?: string | null
  plan?: string; option?: string; latest_nav?: string | null; latest_nav_date?: string | null; nav_gap_pct?: number | null
}
export interface SchemeTask { scheme_key: string; raw_name: string; rows: number; reason: string; candidates: Candidate[]; suggested_scheme_id: string | null; cas_implied_nav: string | null }
export interface Tasks {
  member: { needed: boolean; header_name: string | null; pan_masked: string | null; family_members: { id: string; display_name: string; pan_last4: string | null }[] }
  schemes: SchemeTask[]
  txn_types: { desc_key: string; example: string; rows: number }[]
  folios: { scheme_key: string; candidates: { folio_hash: string; folio_masked: string }[] }[]
  soft_duplicates: { row_id: string; row_number: number; scheme: string; date: string; units: string; amount: string }[]
}
export interface HoldingPreview { row_id: string; scheme_name: string; folio_masked: string; cas_units: string | null; ledger_units_before: string; new_units: string; derived_units: string; diff: string | null; ok: boolean }
export interface Batch {
  batch_id: string; file_name: string; status: string; uploaded_at: string; confirmed_at: string | null; rollback_reason: string | null
  member_id: string | null; pan_masked: string; header_name: string | null; period: { from: string | null; to: string | null }
  counts: Record<string, number>; holdings: { rows: number; exited: number; units_ok: number; units_mismatch: number }
  control_totals: Record<string, { reported: string | null; sum_of_rows: string | null; ok: boolean | null }>
  switch_pairs: { paired: number; unpaired: number }; missing_in_file: { count: number; sample: unknown[] }
  holding_preview: HoldingPreview[]; tasks: Tasks; blocking: string[]; reconciliation_mismatch: boolean; can_confirm: boolean
  identical_file_batches: string[]; notes?: string[]
}
export interface HistoryItem { batch_id: string; file_name: string; status: string; uploaded_at: string; confirmed_at: string | null; pan_masked: string; header_name: string | null; counts: Record<string, number> }
export interface RowItem { id: string; row_number: number; kind: string; status: string; raw: Record<string, string>; normalised: Record<string, unknown>; issues: { code: string; severity: string; message: string }[] }

export const TXN_TYPES = ['PURCHASE', 'SIP_PURCHASE', 'REDEMPTION', 'SWITCH_IN', 'SWITCH_OUT', 'DIVIDEND_PAYOUT', 'DIVIDEND_REINVEST', 'BONUS', 'STP_IN', 'STP_OUT', 'SWP', 'NON_FINANCIAL', 'OTHER']

export const uploadCas = async (file: File) => {
  const fd = new FormData(); fd.append('file', file)
  return (await api.post<Batch>('/imports/cas/upload', fd)).data
}
export const getBatch = async (id: string) => (await api.get<Batch>(`/imports/${id}/preview`)).data
export const getHistory = async () => (await api.get<{ items: HistoryItem[] }>('/imports/history')).data.items
export const getRows = async (id: string, status: string, kind: string, offset: number) =>
  (await api.get<{ total: number; items: RowItem[] }>(`/imports/${id}/rows`, { params: { status: status || undefined, kind: kind || undefined, limit: 50, offset } })).data
export const resolve = async (id: string, items: Record<string, unknown>[]) => (await api.post<Batch>(`/imports/${id}/resolutions`, { items })).data
export const confirmBatch = async (id: string, accept_mismatch: boolean, skip_rows: string[] = []) => (await api.post<Batch>(`/imports/${id}/confirm`, { accept_mismatch, skip_rows })).data
export const rollbackBatch = async (id: string, reason: string) => (await api.post<Batch>(`/imports/${id}/rollback`, { reason })).data
export const getReconciliation = async (id: string) => (await api.get<{ items: { check: string; label: string; expected: string; actual: string; diff: string; severity: string; status: string }[] }>(`/imports/${id}/reconciliation`)).data

export function problemMessage(err: unknown): string {
  const e = err as { response?: { data?: { title?: string; details?: unknown; detail?: string } }; message?: string }
  const d = e.response?.data
  if (d?.title) return Array.isArray(d.details) && d.details.length ? `${d.title}: ${(d.details as unknown[]).filter((x) => typeof x === 'string').join('; ')}` : d.title
  return d?.detail ?? e.message ?? 'Something went wrong'
}
