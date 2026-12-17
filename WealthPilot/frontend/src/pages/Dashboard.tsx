import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, CalendarClock, Landmark, PieChart as PieIcon, TrendingUp, Upload, Wallet } from 'lucide-react'
import { Link } from 'react-router-dom'
import { YearlyReturn } from '@/components/YearlyReturn'
import { Donut, ValueChart } from '@/components/charts'
import { useMe } from '@/app/useMe'
import { CLASS_COLOR, CLASS_LABEL } from '@/lib/assetClass'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { fmtCompact, fmtDate, fmtMoney, fmtPct, signTone } from '@/lib/format'
import { getOverview, getSummary, getValueHistory, type Summary } from '@/lib/portfolioApi'
import { getFunds, type FundRow } from '@/lib/analyticsApi'
import { getSips } from '@/lib/sipApi'

const SeeAll = ({ to, text }: { to: string; text: string }) => <Link to={to} className="inline-flex items-center gap-1 text-sm font-semibold text-primary hover:underline">{text} <ArrowRight className="size-3.5" /></Link>

export function Dashboard() {
  const me = useMe()
  const sum = useQuery({ queryKey: ['summary'], queryFn: getSummary })
  const ov = useQuery({ queryKey: ['overview'], queryFn: getOverview })
  const hist = useQuery({ queryKey: ['value-history'], queryFn: getValueHistory })
  const sips = useQuery({ queryKey: ['sips'], queryFn: getSips })
  const funds = useQuery({ queryKey: ['analytics-funds'], queryFn: getFunds })
  const xirrOf = new Map((funds.data ?? []).map((f) => [f.scheme + '|' + f.member, f]))
  const s = sum.data
  const o = ov.data
  const fd = o?.fixed_deposits

  if (sum.isLoading || ov.isLoading) return <PageHeader title="Dashboard" subtitle="Loading your portfolio…" />
  if (!s || !o || (s.holdings_open === 0 && !(fd && fd.count > 0))) {
    return (
      <div>
        <PageHeader title="Dashboard" />
        <Card><EmptyState icon={<Upload className="size-6" />} title="Let's bring in your portfolio" action={me.can_write && !me.scoped ? <Link to="/imports"><Button variant="primary" icon={<Upload className="size-4" />}>Import a statement</Button></Link> : undefined}>
          Upload your MF Central statement and your family's mutual fund value, gains and allocation will appear here. You can also add fixed deposits.
        </EmptyState></Card>
      </div>
    )
  }

  const hasFunds = s.holdings_open > 0
  const issues = s.missing_nav.length + s.stale_nav.length
  const soon = (fd?.next_maturities ?? []).filter((m) => m.state === 'MATURED' || m.days_to_maturity <= 30)
  const sipTotals = sips.data?.totals
  return (
    <div className="space-y-6">
      <PageHeader title="Family portfolio" subtitle={<>Mutual funds valued at AMFI NAV of <b>{fmtDate(s.as_of)}</b>{fd && fd.count > 0 ? <>, plus {fd.count} fixed deposit{fd.count > 1 ? 's' : ''} at their accrued value</> : null}.</>}
        action={me.scoped ? undefined : <Link to="/integrations"><Button icon={<TrendingUp className="size-4" />}>Update NAVs</Button></Link>} />

      {soon.length > 0 && !me.scoped && (
        <Alert tone="warning" title={soon.some((m) => m.state === 'MATURED') ? 'A fixed deposit has matured' : 'A fixed deposit matures soon'}>
          {soon.slice(0, 3).map((m) => `${m.name}: ${fmtMoney(m.maturity_value)} ${m.state === 'MATURED' ? 'is due' : `on ${fmtDate(m.maturity_date)}`}`).join(' · ')}. Decide whether to renew or withdraw it, then update it under <Link to="/fixed-deposits" className="font-semibold underline">Fixed Deposits</Link>.
        </Alert>
      )}
      {issues > 0 && (
        <Alert tone="warning" title={s.missing_nav.length ? `${s.missing_nav.length} fund(s) have no NAV` : `${s.stale_nav.length} fund(s) have an old NAV`}>
          Totals may be understated until NAVs are refreshed. {!me.scoped && <Link to="/integrations" className="font-semibold underline">Go to Integrations</Link>}
        </Alert>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <Stat label="Total investments" value={fmtCompact(o.total.value)} sub={fmtMoney(o.total.value)} icon={<Landmark className="size-4" />} />
        <Stat label="Invested" value={fmtCompact(o.total.invested)} sub="Fund cost plus FD deposits" />
        <Stat label="Absolute gain" value={fmtCompact(o.total.gain)} tone={signTone(o.total.gain)} sub={`${fmtPct(o.total.gain_pct)} on invested, whatever the time taken · includes FD interest`} />
        <Stat label="Yearly return (XIRR)" value={o.mutual_funds.xirr_pct != null ? `${o.mutual_funds.xirr_pct}%` : '—'} tone={signTone(o.mutual_funds.xirr_pct)}
          sub={o.mutual_funds.xirr_pct != null ? `Funds, like an FD paying ${o.mutual_funds.xirr_pct}% a year${fd?.avg_effective_rate_pct ? ` · your FDs average ${fd.avg_effective_rate_pct}%` : ''}` : 'Needs fund transactions and NAVs'} />
        <Stat label="Fixed deposits" value={fd && fd.count > 0 ? fmtCompact(fd.value) : '—'} sub={fd && fd.count > 0 ? `${fmtCompact(fd.interest_so_far)} interest so far · ${fd.count} deposit${fd.count > 1 ? 's' : ''}` : 'None added yet'} icon={<Wallet className="size-4" />} />
      </div>

      {fd && fd.count > 0 && (
        <Card>
          <div className="mb-2 flex items-center justify-between text-sm"><span className="font-semibold">How your money is held</span><span className="text-muted">Funds can rise and fall; a fixed deposit pays a fixed rate</span></div>
          <div className="flex h-3 overflow-hidden rounded-full bg-slate-100" role="img" aria-label={`Mutual funds ${o.total.mutual_funds_pct}%, fixed deposits ${o.total.fixed_deposits_pct}%`}>
            <div style={{ width: `${o.total.mutual_funds_pct}%`, background: CLASS_COLOR.EQUITY }} />
            <div style={{ width: `${o.total.fixed_deposits_pct}%`, background: CLASS_COLOR.FIXED_DEPOSIT }} />
          </div>
          <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-sm">
            <span className="flex items-center gap-2"><span className="size-3 rounded-sm" style={{ background: CLASS_COLOR.EQUITY }} />Mutual funds <b className="num">{o.total.mutual_funds_pct}%</b> <span className="text-muted">{fmtCompact(o.mutual_funds.value)}</span></span>
            <span className="flex items-center gap-2"><span className="size-3 rounded-sm" style={{ background: CLASS_COLOR.FIXED_DEPOSIT }} />Fixed deposits <b className="num">{o.total.fixed_deposits_pct}%</b> <span className="text-muted">{fmtCompact(fd.value)}</span></span>
          </div>
        </Card>
      )}

      {hasFunds && (
        <Card>
          <CardHeader title="Mutual fund value over time" hint="Portfolio value at each week's NAV, against the net money you put in (purchases minus redemptions). Fixed deposits are not in this chart." />
          {hist.data && hist.data.points.length > 1 ? <ValueChart points={hist.data.points} /> : <p className="py-10 text-center text-sm text-muted">The chart appears once NAV history is loaded.{!me.scoped && <> <Link to="/integrations" className="font-semibold text-primary underline">Go to Integrations</Link></>}</p>}
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-5">
        <Card className="lg:col-span-2">
          <CardHeader title="Asset allocation" hint="Everything you hold, funds and deposits together." />
          <Donut slices={o.allocation.map((a) => ({ ...a, count: 0 }))} colorFor={(n) => CLASS_COLOR[n] ?? '#94a3b8'} />
          <ul className="mt-2 space-y-2">
            {o.allocation.map((a) => (
              <li key={a.name} className="flex items-center justify-between text-sm">
                <span className="flex items-center gap-2"><span className="size-3 rounded-sm" style={{ background: CLASS_COLOR[a.name] ?? '#94a3b8' }} />{CLASS_LABEL[a.name] ?? a.name}</span>
                <span className="num"><b>{a.share_pct}%</b> <span className="text-muted">· {fmtCompact(a.value)}</span></span>
              </li>
            ))}
          </ul>
        </Card>

        {fd && fd.count > 0 ? (
          <Card className="lg:col-span-3 p-0">
            <div className="p-5 pb-2"><CardHeader title="Fixed deposits" action={me.scoped ? undefined : <SeeAll to="/fixed-deposits" text="Manage" />} /></div>
            <table className="tbl">
              <thead><tr><th>Deposit</th><th className="r">Worth today</th><th className="r">At maturity</th><th>Matures</th></tr></thead>
              <tbody>{fd.next_maturities.map((m) => (
                <tr key={m.id}>
                  <td className="max-w-64"><div className="truncate font-medium">{m.name}</div><div className="text-xs text-muted">{m.member}{m.goal ? ` · ${m.goal}` : ''} · {Number((Number(m.rate) * 100).toFixed(2))}%</div></td>
                  <td className="r num">{fmtMoney(m.value_today)}</td><td className="r num">{fmtMoney(m.maturity_value)}</td>
                  <td>{m.state === 'MATURED' ? <Badge tone="warn">Matured</Badge> : <>{fmtDate(m.maturity_date)}<div className="text-xs text-muted">in {m.days_to_maturity} days</div></>}</td>
                </tr>
              ))}</tbody>
            </table>
            {fd.count > fd.next_maturities.length && <p className="px-5 py-3 text-xs text-muted">Showing the next {fd.next_maturities.length} of {fd.count} deposits.</p>}
          </Card>
        ) : (
          <Card className="lg:col-span-3 p-0">
            <div className="p-5 pb-2"><CardHeader title="Largest holdings" action={<SeeAll to="/investments" text="All investments" />} /></div>
            <HoldingsTable s={s} xirrOf={xirrOf} fdRate={fd?.avg_effective_rate_pct} />
          </Card>
        )}
      </div>

      {fd && fd.count > 0 && hasFunds && (
        <Card className="p-0">
          <div className="p-5 pb-2"><CardHeader title="Largest holdings" action={<SeeAll to="/investments" text="All investments" />} /></div>
          <HoldingsTable s={s} xirrOf={xirrOf} fdRate={fd?.avg_effective_rate_pct} />
        </Card>
      )}

      {sipTotals && sipTotals.active > 0 && (
        <Card>
          <CardHeader title="Monthly SIPs" action={<SeeAll to="/sip" text="SIP details" />} />
          <div className="flex flex-wrap items-center gap-x-8 gap-y-2 text-sm">
            <span className="flex items-center gap-2"><CalendarClock className="size-4 text-muted" /><b className="num">{fmtMoney(sipTotals.monthly_outflow)}</b> goes into {sipTotals.active} SIPs each month</span>
            {sipTotals.with_missed > 0 && <Badge tone="warn">{sipTotals.with_missed} missed an instalment</Badge>}
            {sipTotals.may_have_stopped > 0 && <Badge tone="info">{sipTotals.may_have_stopped} may have stopped</Badge>}
          </div>
        </Card>
      )}

      <Card className="p-0">
        <div className="p-5 pb-2"><CardHeader title="By family member" action={me.scoped ? undefined : <SeeAll to="/family-portfolio" text="Details" />} /></div>
        <table className="tbl">
          <thead><tr><th>Member</th><th className="r">Mutual funds</th>{fd && fd.count > 0 && <th className="r">Fixed deposits</th>}<th className="r">Total</th><th className="r">Share</th></tr></thead>
          <tbody>{o.by_member.map((m) => (
            <tr key={m.name}><td className="font-medium">{m.name}</td><td className="r num">{fmtMoney(m.mutual_funds)}</td>{fd && fd.count > 0 && <td className="r num">{fmtMoney(m.fixed_deposits)}</td>}<td className="r num font-medium">{fmtMoney(m.total)}</td><td className="r num">{m.share_pct}%</td></tr>
          ))}</tbody>
        </table>
      </Card>

      <p className="flex items-start gap-2 text-xs text-muted"><PieIcon className="mt-0.5 size-3.5 shrink-0" /><span><AlertTriangle className="mr-1 inline size-3.5" />{s.cost_basis_note} Fixed deposit values are estimates that grow day by day at the effective rate and are before tax. Returns such as XIRR and the fixed-deposit comparison are under Portfolio Analytics.</span></p>
    </div>
  )
}

function HoldingsTable({ s, xirrOf, fdRate }: { s: Summary; xirrOf: Map<string, FundRow>; fdRate: string | null | undefined }) {
  return (
    <table className="tbl">
      <thead><tr><th>Fund</th><th className="r">Value</th><th className="r">Share</th><th className="r" title="Absolute gain on money invested">Absolute gain</th><th className="r" title="Annualised from your purchase dates">Yearly (XIRR)</th></tr></thead>
      <tbody>{s.top_holdings.map((h) => (
        <tr key={h.scheme + h.member}><td className="max-w-72"><div className="truncate font-medium" title={h.scheme}>{h.scheme}</div><div className="text-xs text-muted">{h.member}</div></td>
          <td className="r num">{fmtMoney(h.value)}</td><td className="r num">{h.share_pct}%</td>
          <td className="r"><Badge tone={signTone(h.gain_pct)}>{fmtPct(h.gain_pct)}</Badge></td>
          <td className="r"><YearlyReturn xirr={xirrOf.get(h.scheme + '|' + h.member)?.xirr_pct} firstDate={xirrOf.get(h.scheme + '|' + h.member)?.first_date} fdRate={fdRate} /></td></tr>
      ))}</tbody>
    </table>
  )
}
