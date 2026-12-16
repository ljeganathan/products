import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FileSpreadsheet, Info, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useMe } from '@/app/useMe'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { CLASS_LABEL } from '@/lib/assetClass'
import { fmtCompact, fmtDate, fmtMoney, fmtUnits, signTone } from '@/lib/format'
import { deleteTaxRule, downloadExport, fractionToPct, getCapitalGains, getTaxRules, pctToFraction, saveTaxRule, type GainRow } from '@/lib/reportsApi'

const TERM: Record<GainRow['term'], { label: string; tone: 'ok' | 'warn' | 'info' }> = { LONG: { label: 'Long term', tone: 'ok' }, SHORT: { label: 'Short term', tone: 'warn' }, UNKNOWN: { label: 'No rule', tone: 'info' } }
const errText = (e: unknown) => (e as { response?: { data?: { title?: string } } })?.response?.data?.title ?? 'Something went wrong'

function Downloads({ fy }: { fy?: string }) {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const go = async (k: 'holdings' | 'transactions' | 'capital-gains') => {
    setBusy(k); setErr('')
    try { await downloadExport(k, k === 'capital-gains' ? fy : undefined) } catch (e) { setErr(errText(e)) } finally { setBusy('') }
  }
  const items: [Parameters<typeof go>[0], string, string][] = [
    ['holdings', 'Holdings', 'Every fund you hold now, with value, cost and gain.'],
    ['transactions', 'Transactions', 'The full ledger, oldest changes last.'],
    ['capital-gains', 'Capital gains', fy ? `Sales in ${fy}, with terms.` : 'Every sale, with terms.'],
  ]
  return (
    <Card>
      <CardHeader title="Download as Excel" hint="Folios show their last four digits only, and PAN is never included." />
      <div className="grid gap-3 sm:grid-cols-3">
        {items.map(([k, t, d]) => (
          <div key={k} className="rounded-xl border border-border p-4">
            <div className="flex items-center gap-2 font-semibold"><FileSpreadsheet className="size-4 text-primary" />{t}</div>
            <p className="mb-3 mt-1 text-sm text-muted">{d}</p>
            <Button size="sm" loading={busy === k} icon={<Download className="size-4" />} onClick={() => go(k)}>Download</Button>
          </div>
        ))}
      </div>
      {err && <Alert tone="error" className="mt-3">{err}</Alert>}
    </Card>
  )
}

function Rules() {
  const me = useMe()
  const qc = useQueryClient()
  const rules = useQuery({ queryKey: ['tax-rules'], queryFn: getTaxRules, enabled: !me.scoped })
  const empty = { asset_class: 'EQUITY', effective_from: '', months: '12', stcg: '', ltcg: '', exempt: '', note: '' }
  const [f, setF] = useState(empty)
  const [err, setErr] = useState('')
  const done = () => { qc.invalidateQueries({ queryKey: ['tax-rules'] }); qc.invalidateQueries({ queryKey: ['capital-gains'] }) }
  const save = useMutation({
    mutationFn: () => {
      const s = pctToFraction(f.stcg), l = pctToFraction(f.ltcg)
      if (s === null || l === null) throw new Error('Rates are percentages such as 12.5')
      return saveTaxRule({ asset_class: f.asset_class, effective_from: f.effective_from, long_term_months: Number(f.months), stcg_rate: s || null, ltcg_rate: l || null, ltcg_exempt_per_fy: f.exempt || null, note: f.note || null })
    },
    onSuccess: () => { setF(empty); setErr(''); done() },
    onError: (e) => setErr(e instanceof Error && !('response' in e) ? e.message : errText(e)),
  })
  const del = useMutation({ mutationFn: deleteTaxRule, onSuccess: done })
  if (me.scoped) return null
  return (
    <Card>
      <CardHeader title="Tax rules" hint="Tax rates and holding periods change, so none is built in. Enter the rules in force (check them with a tax professional) and the date each took effect; a sale uses the latest rule dated on or before it." />
      {rules.data && rules.data.length > 0 ? (
        <table className="tbl mb-4">
          <thead><tr><th>Class</th><th>From</th><th className="r">Long term after</th><th className="r">Short-term rate</th><th className="r">Long-term rate</th><th className="r">Yearly exemption</th><th /></tr></thead>
          <tbody>{rules.data.map((r) => (
            <tr key={r.id}><td>{CLASS_LABEL[r.asset_class] ?? r.asset_class}</td><td>{fmtDate(r.effective_from)}</td><td className="r num">{r.long_term_months} months</td>
              <td className="r num">{r.stcg_rate ? `${fractionToPct(r.stcg_rate)}%` : '—'}</td><td className="r num">{r.ltcg_rate ? `${fractionToPct(r.ltcg_rate)}%` : '—'}</td><td className="r num">{r.ltcg_exempt_per_fy ? fmtMoney(r.ltcg_exempt_per_fy) : '—'}</td>
              <td className="r">{me.is_owner && <button className="text-muted hover:text-red-600" aria-label="Delete rule" onClick={() => { if (confirm('Delete this rule? The change is recorded in the audit log.')) del.mutate(r.id) }}><Trash2 className="size-4" /></button>}</td></tr>
          ))}</tbody>
        </table>
      ) : <p className="mb-4 text-sm text-muted">No rules yet. Until you add one, gains are shown without a term or a tax estimate.</p>}
      {me.is_owner ? (
        <form className="grid gap-3 sm:grid-cols-6" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
          <label className="text-sm sm:col-span-2"><span className="mb-1 block font-medium">Asset class</span>
            <select className="field" value={f.asset_class} onChange={(e) => setF({ ...f, asset_class: e.target.value })}>{Object.entries(CLASS_LABEL).filter(([k]) => k !== 'FIXED_DEPOSIT').map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="text-sm sm:col-span-2"><span className="mb-1 block font-medium">Takes effect on</span><input className="field" type="date" required value={f.effective_from} onChange={(e) => setF({ ...f, effective_from: e.target.value })} /></label>
          <label className="text-sm sm:col-span-2"><span className="mb-1 block font-medium">Long term after (months)</span><input className="field" type="number" min={0} max={120} required value={f.months} onChange={(e) => setF({ ...f, months: e.target.value })} /></label>
          <label className="text-sm sm:col-span-2"><span className="mb-1 block font-medium">Short-term rate (%)</span><input className="field" inputMode="decimal" placeholder="e.g. 20" value={f.stcg} onChange={(e) => setF({ ...f, stcg: e.target.value })} /></label>
          <label className="text-sm sm:col-span-2"><span className="mb-1 block font-medium">Long-term rate (%)</span><input className="field" inputMode="decimal" placeholder="e.g. 12.5" value={f.ltcg} onChange={(e) => setF({ ...f, ltcg: e.target.value })} /></label>
          <label className="text-sm sm:col-span-2"><span className="mb-1 block font-medium">Long-term gain exempt each year (₹)</span><input className="field" inputMode="decimal" placeholder="optional" value={f.exempt} onChange={(e) => setF({ ...f, exempt: e.target.value })} /></label>
          <div className="sm:col-span-6 flex items-center gap-3"><Button type="submit" variant="primary" loading={save.isPending}>Save rule</Button>{err && <span className="text-sm text-red-600">{err}</span>}<span className="text-xs text-muted">Saving a class and date that already exists updates it.</span></div>
        </form>
      ) : <p className="text-sm text-muted">Only an owner can change the rules.</p>}
    </Card>
  )
}

export function Reports() {
  const me = useMe()
  const [fy, setFy] = useState('')
  const cg = useQuery({ queryKey: ['capital-gains', fy], queryFn: () => getCapitalGains(fy || undefined) })
  const d = cg.data
  return (
    <div className="space-y-6">
      <PageHeader title="Reports" subtitle="Capital gains from your sales, and Excel downloads of what you hold." />
      <Downloads fy={fy || undefined} />
      <Card className="p-0">
        <div className="p-5 pb-3"><CardHeader title="Realised capital gains" hint="From the FIFO lots: each sale is matched to the oldest units first."
          action={<select className="field max-w-44" value={fy} onChange={(e) => setFy(e.target.value)} aria-label="Financial year"><option value="">All years</option>{d?.fy_options.map((o) => <option key={o}>{o}</option>)}</select>} /></div>
        {d && d.rows.length === 0 ? <EmptyState icon={<Info className="size-6" />} title="No sales yet">When you redeem or switch out of a fund, the gain appears here.</EmptyState> : d && (
          <div className="space-y-4 px-5 pb-5">
            {d.missing_rules.length > 0 && <Alert tone="warning" title="Terms and tax need a rule">No tax rule is set for {d.missing_rules.map((c) => CLASS_LABEL[c] ?? c).join(', ')}, so those sales show no term and no tax estimate.{me.is_owner ? ' Add one below.' : ' Ask the owner to add one.'}</Alert>}
            {d.warnings.length > 0 && <Alert tone="warning" title="Some sales need a look">{d.warnings.slice(0, 3).join(' · ')}</Alert>}
            <div className="grid gap-4 sm:grid-cols-4">
              <Stat label="Sale proceeds" value={fmtCompact(d.totals.proceeds)} sub={fmtMoney(d.totals.proceeds)} />
              <Stat label="Cost of units sold" value={fmtCompact(d.totals.cost)} sub={fmtMoney(d.totals.cost)} />
              <Stat label="Realised gain" value={fmtCompact(d.totals.gain)} tone={signTone(d.totals.gain)} sub={fmtMoney(d.totals.gain)} />
              <Stat label="Tax estimate" value={d.totals.tax_estimate ? fmtCompact(d.totals.tax_estimate) : '—'} sub={d.totals.tax_estimate ? 'Informational only' : 'Needs a tax rule'} />
            </div>
            <div className="overflow-x-auto"><table className="tbl">
              <thead><tr><th>Year</th><th>Class</th><th>Term</th><th className="r">Proceeds</th><th className="r">Cost</th><th className="r">Gain</th><th className="r">Taxable</th><th className="r">Tax estimate</th></tr></thead>
              <tbody>{d.summary.map((b, i) => (
                <tr key={i}><td>{b.fy}</td><td>{CLASS_LABEL[b.asset_class] ?? b.asset_class}</td><td><Badge tone={TERM[b.term].tone}>{TERM[b.term].label}</Badge></td>
                  <td className="r num">{fmtMoney(b.proceeds)}</td><td className="r num">{fmtMoney(b.cost)}</td><td className="r num"><span className={signTone(b.gain) === 'bad' ? 'text-red-600' : ''}>{fmtMoney(b.gain)}</span></td>
                  <td className="r num">{b.taxable_gain ? fmtMoney(b.taxable_gain) : '—'}</td><td className="r num">{b.tax_estimate ? fmtMoney(b.tax_estimate) : '—'}</td></tr>
              ))}</tbody>
            </table></div>
            <details className="rounded-xl border border-border">
              <summary className="cursor-pointer px-4 py-3 text-sm font-semibold">Every sale, lot by lot ({d.rows.length})</summary>
              <div className="overflow-x-auto"><table className="tbl">
                <thead><tr><th>Sold</th><th>Bought</th><th>Fund</th><th className="r">Units</th><th className="r">Proceeds</th><th className="r">Cost</th><th className="r">Gain</th><th>Held</th><th>Term</th></tr></thead>
                <tbody>{d.rows.map((r, i) => (
                  <tr key={i}><td>{fmtDate(r.sold)}</td><td>{fmtDate(r.bought)}</td><td className="max-w-64"><div className="truncate" title={r.scheme}>{r.scheme}</div><div className="text-xs text-muted">{r.member}</div></td>
                    <td className="r num">{fmtUnits(r.units)}</td><td className="r num">{fmtMoney(r.proceeds)}</td><td className="r num">{fmtMoney(r.cost)}</td><td className="r num"><span className={signTone(r.gain) === 'bad' ? 'text-red-600' : ''}>{fmtMoney(r.gain)}</span></td>
                    <td className="num">{r.days} days</td><td><Badge tone={TERM[r.term].tone}>{TERM[r.term].label}</Badge></td></tr>
                ))}</tbody>
              </table></div>
            </details>
            <p className="text-xs text-muted">{d.note}</p>
          </div>
        )}
      </Card>
      <Rules />
    </div>
  )
}
