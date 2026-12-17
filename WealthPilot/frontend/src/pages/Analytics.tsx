import { useQuery } from '@tanstack/react-query'
import { Info, Landmark, ShieldAlert, TrendingDown, TrendingUp } from 'lucide-react'
import { useState } from 'react'
import { CompareChart } from '@/components/charts'
import { Badge } from '@/components/ui/badge'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { fmtCompact, fmtDate, fmtMoney, fmtPct, signTone } from '@/lib/format'
import { FilterBar } from '@/components/FilterBar'
import { NO_FILTER, type Filters } from '@/lib/filters'
import { type Concentration, getConcentration, getFd, getFunds, getRealised, getReturns, getTrailing } from '@/lib/analyticsApi'
import { getMembers } from '@/lib/portfolioApi'
import { cn } from '@/lib/utils'

const TABS = [['returns', 'Returns & FD comparison'], ['funds', 'Fund by fund'], ['trailing', 'Trailing returns'], ['risk', 'Concentration'], ['realised', 'Realised gains']] as const
type Tab = (typeof TABS)[number][0]
const COMPOUND = [['quarterly', 'Quarterly (most banks)'], ['monthly', 'Monthly'], ['half_yearly', 'Half-yearly'], ['annual', 'Yearly']]

const duration = (days: number) => { const y = Math.floor(days / 365); const m = Math.round((days - y * 365) / 30.4); return [y ? `${y} yr` : '', m ? `${m} mo` : ''].filter(Boolean).join(' ') || `${days} days` }
const tone = (v: string | null | undefined) => signTone(v)

export function Analytics() {
  const [tab, setTab] = useState<Tab>('returns')
  return (
    <div className="space-y-6">
      <PageHeader title="Portfolio Analytics" subtitle="What your mutual funds actually earned, in plain terms, and how that compares with a fixed deposit." />
      <div role="tablist" className="flex flex-wrap gap-1 rounded-xl bg-slate-200/70 p-1">
        {TABS.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={cn('rounded-lg px-4 py-2 text-sm font-semibold transition-colors', tab === k ? 'bg-white text-foreground shadow-sm' : 'text-slate-600 hover:text-foreground')}>{label}</button>
        ))}
      </div>
      {tab === 'returns' && <ReturnsTab />}
      {tab === 'funds' && <FundsTab />}
      {tab === 'trailing' && <TrailingTab />}
      {tab === 'risk' && <RiskTab />}
      {tab === 'realised' && <RealisedTab />}
    </div>
  )
}

function ReturnsTab() {
  const saved = JSON.parse(localStorage.getItem('wp-fd') ?? '{"rate":"7","comp":"quarterly"}') as { rate: string; comp: string }
  const [rate, setRate] = useState(saved.rate)
  const [comp, setComp] = useState(saved.comp)
  const [member, setMember] = useState('')
  const members = useQuery({ queryKey: ['members'], queryFn: getMembers })
  const valid = rate !== '' && Number(rate) >= 0 && Number(rate) <= 50
  const frac = valid ? (Number(rate) / 100).toFixed(6) : '0.07'
  const scope = member ? 'member' : 'family'
  const ret = useQuery({ queryKey: ['returns', scope, member], queryFn: () => getReturns(scope, member) })
  const fd = useQuery({ queryKey: ['fd', frac, comp, scope, member], queryFn: () => getFd(frac, comp, scope, member), enabled: valid })
  const r = ret.data
  const f = fd.data
  const persist = (rt: string, c: string) => localStorage.setItem('wp-fd', JSON.stringify({ rate: rt, comp: c }))

  if (ret.isError) return <Card><EmptyState icon={<Info className="size-6" />} title="No investments to analyse yet">Import a statement and load NAVs first.</EmptyState></Card>
  if (!r) return <p className="text-sm text-muted">Calculating…</p>

  return (
    <div className="space-y-6">
      {(members.data?.length ?? 0) > 1 && (
        <select className="field max-w-60" value={member} onChange={(e) => setMember(e.target.value)} aria-label="Whose portfolio">
          <option value="">Whole family</option>{members.data?.map((m) => <option key={m.id} value={m.id}>{m.display_name}</option>)}
        </select>
      )}

      <Card className="border-primary/30 bg-gradient-to-br from-primary-soft to-white">
        <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-primary"><Landmark className="size-4" />In fixed-deposit terms</div>
        <p className="mt-2 text-lg leading-relaxed">
          Over <b>{duration(r.holding_days)}</b>, your mutual funds earned <b className={cn(tone(r.gain) === 'bad' ? 'text-danger' : 'text-success')}>{fmtMoney(r.gain)}</b>
          {r.xirr_pct != null && <> , like an FD paying <b className={cn(tone(r.xirr_pct) === 'bad' ? 'text-danger' : 'text-success')}>{r.xirr_pct}% a year</b></>}.
        </p>
        {r.xirr_pct == null && <p className="mt-1 text-sm text-muted">The yearly rate could not be calculated ({r.xirr_reason}).</p>}
      </Card>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="You put in" value={fmtCompact(r.invested)} sub={r.withdrawn !== '0.00' ? `${fmtCompact(r.withdrawn)} already taken out` : fmtMoney(r.invested)} />
        <Stat label="Worth today" value={fmtCompact(r.current_value)} sub={`at NAV of ${fmtDate(r.as_of)}`} />
        <Stat label="Absolute gain" value={fmtCompact(r.gain)} tone={tone(r.gain)} sub={`${fmtPct(r.gain_pct)} of money put in`} />
        <Stat label="Avg gain per month" value={fmtCompact(r.avg_gain_per_month)} tone={tone(r.avg_gain_per_month)} sub={`${fmtMoney(r.avg_gain_per_day)} per day, a simple average`} />
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label="Effective annual rate (XIRR)" value={r.xirr_pct != null ? `${r.xirr_pct}%` : '—'} tone={tone(r.xirr_pct)} sub="Counts the date of every rupee" />
        <Stat label="Realised gain" value={fmtCompact(r.realised_gain)} tone={tone(r.realised_gain)} sub="Already sold, locked in" />
        <Stat label="Unrealised gain" value={fmtCompact(r.unrealised_gain)} tone={tone(r.unrealised_gain)} sub="On units you still hold" />
      </div>
      {r.warnings.map((w) => <Alert key={w} tone="warning">{w}</Alert>)}

      <Card>
        <CardHeader title="Mutual funds vs a fixed deposit" hint="Imagine every rupee you invested had gone into an FD on the same day, and every withdrawal had come out of it." />
        <div className="mb-5 flex flex-wrap items-end gap-4">
          <div>
            <label htmlFor="fdrate" className="mb-1 block text-xs font-semibold text-muted">FD interest rate (% a year)</label>
            <div className="flex items-center gap-2"><input id="fdrate" className="field !w-28" inputMode="decimal" value={rate} onChange={(e) => { setRate(e.target.value); persist(e.target.value, comp) }} /><span className="text-sm text-muted">%</span></div>
          </div>
          <div>
            <label htmlFor="fdcomp" className="mb-1 block text-xs font-semibold text-muted">Interest added</label>
            <select id="fdcomp" className="field !w-52" value={comp} onChange={(e) => { setComp(e.target.value); persist(rate, e.target.value) }}>{COMPOUND.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          </div>
          {!valid && <p className="text-sm text-danger">Enter a rate between 0 and 50.</p>}
          {f && <p className="pb-2 text-sm text-muted">Effective yearly rate: <b className="text-foreground">{f.fd_effective_rate_pct}%</b></p>}
        </div>

        {f && (
          <>
            <div className={cn('mb-5 flex items-start gap-3 rounded-xl p-4', f.beat_fd ? 'bg-success-soft' : 'bg-warning-soft')}>
              {f.beat_fd ? <TrendingUp className="mt-0.5 size-6 shrink-0 text-success" /> : <TrendingDown className="mt-0.5 size-6 shrink-0 text-warning" />}
              <div>
                <div className="text-lg font-bold">{f.beat_fd ? 'Your mutual funds beat the FD' : 'A fixed deposit would have done better so far'}</div>
                <p className="text-sm text-slate-700">
                  {f.beat_fd ? 'You are ahead by ' : 'You are behind by '}<b className="num">{fmtMoney(f.excess_over_fd.replace('-', ''))}</b> compared with an FD at {f.fd_rate_pct}%.
                  {f.mf_xirr_pct != null && <> Your funds grew at {f.mf_xirr_pct}% a year against the FD's {f.fd_effective_rate_pct}%.</>}
                </p>
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="rounded-xl border border-border p-4"><div className="text-xs font-semibold uppercase tracking-wide text-primary">Your mutual funds</div>
                <div className="num mt-1 text-2xl font-bold">{fmtMoney(f.mf_value)}</div><div className="text-sm text-muted">Gain {fmtMoney(f.mf_gain)}</div></div>
              <div className="rounded-xl border border-border p-4"><div className="text-xs font-semibold uppercase tracking-wide text-[#a87d00]">Same money in an FD</div>
                <div className="num mt-1 text-2xl font-bold">{fmtMoney(f.fd_value)}</div><div className="text-sm text-muted">Interest {fmtMoney(f.fd_gain)}</div></div>
            </div>
            <div className="mt-5"><CompareChart points={f.series} /></div>
            <ul className="mt-3 space-y-1 text-xs text-muted">{f.notes.map((n) => <li key={n} className="flex gap-2"><Info className="mt-0.5 size-3.5 shrink-0" />{n}</li>)}</ul>
          </>
        )}
      </Card>
    </div>
  )
}

function FundsTab() {
  const [showExited, setShowExited] = useState(false)
  const [f, setF] = useState<Filters>(NO_FILTER)
  const q = useQuery({ queryKey: ['funds'], queryFn: getFunds })
  const rows = (q.data ?? []).filter((r) => (showExited || r.open) && (!f.member || r.member_id === f.member) && (!f.platform || r.platform_id === f.platform))
  const flagged = rows.filter((r) => r.cost_flag).length
  return (
    <div className="space-y-4">
      <FilterBar value={f} onChange={setF} extra={<label className="flex cursor-pointer items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-[var(--primary)]" checked={showExited} onChange={(e) => setShowExited(e.target.checked)} />Include funds you have fully sold</label>} />
      {flagged > 0 && <Alert tone="warning" title={`${flagged} fund(s) differ from your statement's cost`}>Our cost from your transactions differs by more than stamp duty would explain. Check the “Cost check” column.</Alert>}
      <Card className="overflow-x-auto p-0">
        <table className="tbl">
          <thead><tr><th>Fund</th><th className="r">Put in</th><th className="r">Worth</th><th className="r">Absolute gain</th><th className="r" title="Effective annual rate">Yearly rate</th><th>Cost check</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.holding_id}>
              <td className="max-w-80"><div className="truncate font-medium" title={r.scheme}>{r.scheme}</div><div className="text-xs text-muted">{r.member}{!r.open && ' · sold'} · since {fmtDate(r.first_date)}</div></td>
              <td className="r num">{fmtMoney(r.invested)}</td><td className="r num font-medium">{fmtMoney(r.value)}</td>
              <td className="r"><div className={cn('num font-medium', tone(r.gain) === 'bad' ? 'text-danger' : 'text-success')}>{fmtMoney(r.gain)}</div><div className="text-xs text-muted">{fmtPct(r.gain_pct)}</div></td>
              <td className="r"><Badge tone={tone(r.xirr_pct)}>{r.xirr_pct != null ? fmtPct(r.xirr_pct) : '—'}</Badge></td>
              <td>{!r.open ? <span className="text-muted">—</span> : r.cost_flag ? <Badge tone="warn">Differs {fmtMoney(r.cost_diff)}</Badge> : <Badge tone="ok">Matches</Badge>}</td>
            </tr>
          ))}</tbody>
        </table>
      </Card>
      <p className="text-xs text-muted">Yearly rate is annualised from your actual purchase dates (XIRR). For funds held under a year, trust the gain amount more than the yearly rate. “Cost check” compares our cost from your transactions with the cost on your statement; tiny gaps are stamp duty.</p>
    </div>
  )
}

function TrailingTab() {
  const q = useQuery({ queryKey: ['trailing'], queryFn: getTrailing })
  const cols = ['1M', '3M', '6M', '1Y', '3Y', '5Y']
  const missingLong = q.data?.some((r) => r.periods['3Y']?.pct == null)
  return (
    <div className="space-y-4">
      {missingLong && <Alert tone="info" title="3 and 5 year returns need more NAV history">Under Integrations, choose “Load 5-year NAV history”. Periods longer than a year are shown per year (CAGR).</Alert>}
      <Card className="overflow-x-auto p-0">
        <table className="tbl">
          <thead><tr><th>Fund</th>{cols.map((c) => <th key={c} className="r">{c}</th>)}</tr></thead>
          <tbody>{q.data?.map((r) => (
            <tr key={r.scheme}><td className="max-w-72"><div className="truncate font-medium" title={r.scheme}>{r.scheme}</div>{r.option !== 'GROWTH' && <div className="text-xs text-warning">{r.option} option: NAV returns exclude payouts</div>}</td>
              {cols.map((c) => { const p = r.periods[c]; return <td key={c} className="r">{p?.pct != null ? <span className={cn('num font-medium', tone(p.pct) === 'bad' ? 'text-danger' : 'text-success')}>{fmtPct(p.pct)}</span> : <span className="text-muted">n/a</span>}</td> })}</tr>
          ))}</tbody>
        </table>
      </Card>
      <p className="text-xs text-muted">Fund performance over fixed periods, from NAV to NAV. This is the fund's own return, not yours, because it ignores when you bought. Past performance is not a promise.</p>
    </div>
  )
}

function RiskTab() {
  const q = useQuery({ queryKey: ['concentration'], queryFn: getConcentration })
  const c = q.data
  if (!c?.hhi) return <Card><EmptyState icon={<ShieldAlert className="size-6" />} title="Nothing to measure yet">Import a statement and load NAVs.</EmptyState></Card>
  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label="Effective number of funds" value={c.effective_funds ?? '—'} sub="Higher means more spread out" />
        <Stat label="Largest fund" value={`${c.top1_pct}%`} sub="Share of the portfolio" />
        <Stat label="Top 5 funds" value={`${c.top5_pct}%`} sub="Share of the portfolio" />
      </div>
      {c.flags.map((f) => <Alert key={f} tone="warning" title="Concentration flag">{f}</Alert>)}
      <div className="grid gap-5 lg:grid-cols-2">
        {[['By fund', c.schemes], ['By fund house', c.amcs]].map(([title, list]) => (
          <Card key={title as string} className="p-0"><div className="p-5 pb-2"><CardHeader title={title as string} /></div>
            <table className="tbl"><tbody>{(list as Concentration['schemes']).map((s) => (
              <tr key={s.name}><td className="max-w-64"><div className="truncate" title={s.name}>{s.name}</div><div className="mt-1 h-1.5 rounded-full bg-slate-100"><div className="h-full rounded-full bg-primary" style={{ width: `${Math.min(100, Number(s.share_pct))}%` }} /></div></td><td className="r num font-semibold">{s.share_pct}%</td></tr>
            ))}</tbody></table></Card>
        ))}
      </div>
      <p className="text-xs text-muted">Flags appear when one fund is over 25% or one fund house is over 40% of your portfolio. They are prompts to look, not advice to sell.</p>
    </div>
  )
}

function RealisedTab() {
  const q = useQuery({ queryKey: ['realised'], queryFn: getRealised })
  const d = q.data
  if (!d || d.rows.length === 0) return <Card><EmptyState icon={<Info className="size-6" />} title="No sales yet">Gains appear here once you redeem or switch out of a fund.</EmptyState></Card>
  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-3">{d.by_fy.map((f) => <Stat key={f.fy} label={f.fy} value={fmtCompact(f.gain)} tone={tone(f.gain)} sub={`${fmtMoney(f.proceeds)} received · cost ${fmtMoney(f.cost)}`} />)}</div>
      <Card className="overflow-x-auto p-0">
        <table className="tbl">
          <thead><tr><th>Date</th><th>Fund</th><th className="r">Units</th><th className="r">Received</th><th className="r">Cost</th><th className="r">Gain</th></tr></thead>
          <tbody>{d.rows.map((r, i) => (
            <tr key={i}><td className="whitespace-nowrap">{fmtDate(r.date)}</td><td className="max-w-72 truncate" title={r.scheme}>{r.scheme}</td><td className="r num">{r.units}</td><td className="r num">{fmtMoney(r.proceeds)}</td><td className="r num">{fmtMoney(r.cost)}</td>
              <td className={cn('r num font-medium', tone(r.gain) === 'bad' ? 'text-danger' : 'text-success')}>{fmtMoney(r.gain)}</td></tr>
          ))}</tbody>
        </table>
      </Card>
      <p className="text-xs text-muted">{d.note}</p>
    </div>
  )
}
