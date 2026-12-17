import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Briefcase } from 'lucide-react'
import { useState } from 'react'
import { CLASS_LABEL } from '@/lib/assetClass'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { EmptyState, PageHeader } from '@/components/ui/kit'
import { fmtDate, fmtMoney, fmtPct, fmtUnits, signTone } from '@/lib/format'
import { Link } from 'react-router-dom'
import { useMe } from '@/app/useMe'
import { fmtCompact } from '@/lib/format'
import { YearlyReturn } from '@/components/YearlyReturn'
import { FilterBar } from '@/components/FilterBar'
import { NO_FILTER, type Filters } from '@/lib/filters'
import { getFunds } from '@/lib/analyticsApi'
import { getOverview, getPlatforms, getValuation, setPlatform } from '@/lib/portfolioApi'

export function Investments() {
  const qc = useQueryClient()
  const me = useMe()
  const ov = useQuery({ queryKey: ['overview'], queryFn: getOverview })
  const fd = ov.data?.fixed_deposits
  const [exited, setExited] = useState(false)
  const [cls, setCls] = useState('')
  const [f, setF] = useState<Filters>(NO_FILTER)
  const holdings = useQuery({ queryKey: ['valuation', exited], queryFn: () => getValuation(exited) })
  const funds = useQuery({ queryKey: ['analytics-funds'], queryFn: getFunds })
  const xirrById = new Map((funds.data ?? []).map((f) => [f.holding_id, f]))
  const platforms = useQuery({ queryKey: ['platforms'], queryFn: getPlatforms })
  const save = useMutation({ mutationFn: (v: { id: string; platform: string | null }) => setPlatform(v.id, v.platform), onSuccess: () => qc.invalidateQueries({ queryKey: ['valuation'] }) })
  const rows = (holdings.data ?? []).filter((h) => (!cls || h.asset_class === cls) && (!f.member || h.member_id === f.member) && (!f.platform || h.platform_id === f.platform))
  return (
    <div>
      <PageHeader title="Investments" subtitle="Every fund you hold, valued at the latest AMFI NAV. Tell us which platform each one is on." />
      {!me.scoped && (
        <Link to="/fixed-deposits" className="mb-4 flex items-center justify-between rounded-xl border border-border bg-white px-4 py-3 text-sm shadow-sm hover:border-primary">
          <span><b>Fixed deposits</b> <span className="text-muted">{fd && fd.count > 0 ? `${fd.count} deposit${fd.count > 1 ? 's' : ''} worth ${fmtCompact(fd.value)}, ${fmtCompact(fd.interest_so_far)} interest so far` : 'Add your bank FDs to see everything in one place'}</span></span>
          <span className="font-semibold text-primary">{fd && fd.count > 0 ? 'Manage' : 'Add an FD'} →</span>
        </Link>
      )}
      <FilterBar value={f} onChange={setF} extra={<>
        <select aria-label="Asset class" className="field max-w-48" value={cls} onChange={(e) => setCls(e.target.value)}>
          <option value="">All asset classes</option>{Object.entries(CLASS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <label className="flex cursor-pointer items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-[var(--primary)]" checked={exited} onChange={(e) => setExited(e.target.checked)} />Show fully exited funds</label></>} />
      <Card className="overflow-x-auto p-0">
        {holdings.data && holdings.data.length > 0 && rows.length === 0 ? <EmptyState icon={<Briefcase className="size-6" />} title="No funds match these filters">Try another member, platform or asset class.</EmptyState> : holdings.data?.length === 0 ? <EmptyState icon={<Briefcase className="size-6" />} title="No investments yet">Import a statement under Data Imports to see your funds here.</EmptyState> : (
          <table className="tbl">
            <thead><tr><th>Fund</th><th className="r">Units</th><th className="r">NAV</th><th className="r">Value</th><th className="r">Invested</th><th className="r" title="Current value minus money invested, ignoring time">Absolute gain</th><th className="r" title="Annualised from your purchase dates, comparable with an FD rate">Yearly (XIRR)</th><th>Platform</th></tr></thead>
            <tbody>
              {rows.map((h) => (
                <tr key={h.id}>
                  <td className="max-w-80">
                    <div className="truncate font-medium" title={h.scheme}>{h.scheme}</div>
                    <div className="text-xs text-muted">{h.member} · {h.folio_masked} · <Badge className="px-1.5 py-0 text-[10.5px]">{CLASS_LABEL[h.asset_class] ?? h.asset_class}</Badge></div>
                  </td>
                  <td className="r num">{fmtUnits(h.units)}</td>
                  <td className="r num">{h.nav ?? '—'}<div className={`text-xs ${h.nav_stale ? 'font-semibold text-warning' : 'text-muted'}`}>{fmtDate(h.nav_date)}</div></td>
                  <td className="r num font-medium">{fmtMoney(h.market_value)}</td>
                  <td className="r num">{h.cost_basis_stale ? <Badge tone="warn">Needs new statement</Badge> : fmtMoney(h.invested)}</td>
                  <td className="r">{h.gain == null ? '—' : <><div className={`num font-medium ${signTone(h.gain) === 'bad' ? 'text-danger' : 'text-success'}`}>{fmtMoney(h.gain)}</div><div className="text-xs text-muted">{fmtPct(h.gain_pct)}</div></>}</td>
                  <td className="r"><YearlyReturn xirr={xirrById.get(h.id)?.xirr_pct} firstDate={xirrById.get(h.id)?.first_date} fdRate={fd?.avg_effective_rate_pct} /></td>
                  <td>
                    <select aria-label="Platform" className="field !w-36 !py-1.5 text-[13px]" value={h.platform_id ?? ''} onChange={(e) => save.mutate({ id: h.id, platform: e.target.value || null })}>
                      <option value="">Not set</option>{platforms.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                    </select>
                    {h.platform_source === 'SUGGESTED_ARN' && <div className="mt-0.5 text-[11px] text-muted">suggested from ARN</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  )
}
