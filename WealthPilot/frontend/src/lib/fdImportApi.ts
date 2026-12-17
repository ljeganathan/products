import { api } from './api'

export type RowStatus = 'NEW' | 'DUPLICATE' | 'CHANGED' | 'MATCHES_MANUAL' | 'DUPLICATE_IN_FILE' | 'ALREADY_CLOSED' | 'INVALID'
export type Action = 'ADD' | 'UPDATE' | 'LINK' | 'SKIP'
export interface FdImportRow {
  key: string | null; sr: number; status: RowStatus; allowed: Action[]; default: Action; note: string | null; issues: string[]
  account_masked: string | null; branch: string | null; owner: string | null; principal: string | null; maturity_amount: string | null
  maturity_date: string | null; start_date: string | null; interest_rate_pct: string | null
  diffs: { field: string; old: string | null; new: string | null }[]; existing: { id: string; label: string } | null
}
export interface FdImportPreview {
  file: { name: string; bank: string; bank_found: boolean; owner_name: string | null; rows: number }
  suggested_member_id: string | null; rows: FdImportRow[]; counts: Partial<Record<RowStatus, number>>
  totals: { principal: string; stated_principal: string | null; matches_stated: boolean }
  not_in_file: { id: string; label: string; account_last4: string | null; principal: string; maturity_date: string }[]
}
export interface FdImportResult { bank: string; counts: { added: number; updated: number; linked: number; skipped: number }; results: { sr: number; account_masked: string | null; status: RowStatus; action: Action }[] }

const form = (file: File, extra: Record<string, string | undefined>) => {
  const f = new FormData()
  f.append('file', file)
  for (const [k, v] of Object.entries(extra)) if (v) f.append(k, v)
  return f
}
export const previewFdFile = async (file: File, bank?: string, memberId?: string) =>
  (await api.post<FdImportPreview>('/fixed-deposits/import/preview', form(file, { bank, member_id: memberId }))).data
export const commitFdFile = async (file: File, memberId: string, bank: string, decisions: Record<string, Action>) =>
  (await api.post<FdImportResult>('/fixed-deposits/import/commit', form(file, { member_id: memberId, bank, decisions: JSON.stringify(decisions) }))).data
