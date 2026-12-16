import { api } from './api'

export interface GainRow { fy: string; sold: string; bought: string; days: number; scheme: string; member: string; asset_class: string; units: string; proceeds: string; cost: string; gain: string; term: 'LONG' | 'SHORT' | 'UNKNOWN' }
export interface GainBucket { fy: string; asset_class: string; term: 'LONG' | 'SHORT' | 'UNKNOWN'; proceeds: string; cost: string; gain: string; taxable_gain: string | null; tax_estimate: string | null }
export interface CapitalGains {
  fy: string | null; fy_options: string[]; totals: { proceeds: string; cost: string; gain: string; tax_estimate: string | null }
  summary: GainBucket[]; rows: GainRow[]; missing_rules: string[]; warnings: string[]; note: string
}
export interface TaxRule { id: string; asset_class: string; effective_from: string; long_term_months: number; stcg_rate: string | null; ltcg_rate: string | null; ltcg_exempt_per_fy: string | null; note: string | null }
export interface AuditEvent { id: string; at: string; user: string | null; entity_type: string; entity_id: string | null; action: string; before: Record<string, unknown> | null; after: Record<string, unknown> | null; note: string | null; ip: string | null }
export interface AuditPage { total: number; kinds: string[]; actions: string[]; items: AuditEvent[] }
export interface SessionRow { id: string; current: boolean; signed_in: string; last_used: string; ip: string | null; device: string | null }

export const getCapitalGains = async (fy?: string) => (await api.get<CapitalGains>('/reports/capital-gains', { params: fy ? { fy } : {} })).data
export const getTaxRules = async () => (await api.get<{ items: TaxRule[] }>('/reports/tax-rules')).data.items
export const saveTaxRule = async (b: Record<string, unknown>) => (await api.put<TaxRule>('/reports/tax-rules', b)).data
export const deleteTaxRule = async (id: string) => (await api.delete(`/reports/tax-rules/${id}`)).data
export const getAudit = async (p: Record<string, string | number>) => (await api.get<AuditPage>('/audit-log', { params: p })).data
export const getSessions = async () => (await api.get<{ items: SessionRow[] }>('/auth/sessions')).data.items
export const revokeSession = async (id: string) => (await api.delete(`/auth/sessions/${id}`)).data
export const revokeOthers = async () => (await api.post('/auth/sessions/revoke-others')).data

/** Fetches the workbook with the session cookie and hands it to the browser as a download. */
export async function downloadExport(kind: 'holdings' | 'transactions' | 'capital-gains', fy?: string) {
  const r = await api.get(`/reports/export/${kind}`, { params: fy ? { fy } : {}, responseType: 'blob' })
  const url = URL.createObjectURL(r.data as Blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `wealthpilot-${kind}.xlsx`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

/** Rates are stored as fractions (0.125) and typed as percentages (12.5): shift the point in the text, never in a float. */
export function fractionToPct(v: string | null): string {
  if (!v) return ''
  const [i, f = ''] = v.split('.')
  const all = i + f.padEnd(2, '0')
  const cut = i.length + 2
  const whole = all.slice(0, cut).replace(/^0+(?=\d)/, '')
  const frac = all.slice(cut).replace(/0+$/, '')
  return frac ? `${whole}.${frac}` : whole
}
/** '' for empty, null when it is not a plain number. */
export function pctToFraction(v: string): string | null {
  const t = v.trim().replace('%', '')
  if (!t) return ''
  if (!/^\d+(\.\d+)?$/.test(t)) return null
  const [i, f = ''] = t.split('.')
  const all = i + f
  const pos = i.length - 2
  return pos <= 0 ? `0.${'0'.repeat(-pos)}${all}` : `${all.slice(0, pos)}.${all.slice(pos)}`
}
