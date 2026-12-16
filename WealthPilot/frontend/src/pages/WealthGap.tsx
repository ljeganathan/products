import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Calculator, Save, Target } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { fmtCompact, fmtDate, fmtMoney } from '@/lib/format'
import { problemMessage } from '@/lib/importsApi'
import { COMPOUNDING, getGoalProjection, getProjections, getScenarioSettings, putScenarioSettings, runCalculator, saveSnapshot, SCENARIOS, type CalcResult, type GoalProjection, type Scenario } from '@/lib/planApi'

const SC_LABEL: Record<Scenario, string> = { CONSERVATIVE: 'Cautious', BASE: 'Expected', OPTIMISTIC: 'Hopeful' }
const STATUS = { ON_TRACK: { tone: 'ok', text: 'On track' }, NEEDS_ATTENTION: { tone: 'warn', text: 'Needs attention' }, OFF_TRACK: { tone: 'bad', text: 'Off track' } } as const
const pct = (r: string) => String(Number((Number(r) * 100).toFixed(2)))
const rate = (p: string) => (Number(p) / 100).toFixed(6)

function GoalCard({ g }: { g: GoalProjection }) {
  const [sip, setSip] = useState('')
  const [applied, setApplied] = useState('')
  const q = useQuery({ queryKey: ['projection', g.goal_id, applied], queryFn: () => getGoalProjection(g.goal_id, applied || undefined), initialData: applied ? undefined : g })
  const p = q.data ?? g
  const base = p.scenarios.BASE
  const st = STATUS[base.status]
  return (
    <Card className="mb-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold">{p.name}</h3>
          <p className="text-sm text-muted">Needs {fmtMoney(p.target_amount_today)} in today's money by {fmtDate(p.target_date)} · {p.months_left} months left</p>
        </div>
        <Badge tone={st.tone}>{p.overdue ? 'Past its date' : st.text}</Badge>
      </div>
      <div className="mt-3 h-2 overflow-hidden rounded-full bg-slate-100" title="Projected corpus against the future target, expected case"><div className="h-full rounded-full bg-primary" style={{ width: `${Math.min(100, Number(base.progress_projected_pct))}%` }} /></div>
      <p className="mt-1 text-xs text-muted">{base.progress_projected_pct}% of the future target is projected to be there (expected case). You hold {fmtMoney(p.allocated_value)} today{Number(p.of_which_fixed_deposits) > 0 ? `, of which ${fmtMoney(p.of_which_fixed_deposits)} in fixed deposits` : ''}.</p>
      <div className="mt-4 overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="border-b border-border text-left text-xs uppercase tracking-wide text-muted"><th className="p-2" />{SCENARIOS.map((s) => <th key={s} className="p-2 text-right">{SC_LABEL[s]}<div className="font-normal normal-case">{pct(p.assumptions[s].return)}% return · {pct(p.assumptions[s].inflation)}% inflation</div></th>)}</tr></thead>
          <tbody>
            {([['Amount needed then', 'future_target'], ['You are projected to have', 'projected_corpus'], ['Shortfall (wealth gap)', 'wealth_gap'], ['Monthly SIP that would close it', 'required_sip'], ['Extra to add each month', 'extra_monthly']] as const).map(([label, k]) => (
              <tr key={k} className="border-b border-border last:border-0"><td className="p-2">{label}</td>{SCENARIOS.map((s) => <td key={s} className={`num p-2 text-right ${k === 'wealth_gap' && Number(p.scenarios[s][k]) > 0 ? 'text-danger' : ''} ${k === 'extra_monthly' ? 'font-semibold' : ''}`}>{fmtMoney(p.scenarios[s][k])}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
      <form className="mt-4 flex flex-wrap items-end gap-3 rounded-lg bg-slate-50 p-3" onSubmit={(e) => { e.preventDefault(); setApplied(sip) }}>
        <label className="text-sm"><span className="mb-1 block font-medium">What if I invest this much each month?</span>
          <input className="field num w-44" inputMode="decimal" value={sip} onChange={(e) => setSip(e.target.value)} placeholder={Number(p.monthly_sip) ? `Plan: ${p.monthly_sip}` : 'e.g. 15000'} /></label>
        <Button type="submit" variant="secondary" disabled={!sip}>Try it</Button>
        {applied && <Button type="button" variant="ghost" onClick={() => { setApplied(''); setSip('') }}>Back to my plan</Button>}
        <span className="text-xs text-muted">{p.sip_is_what_if ? `Showing ₹${applied} a month. Nothing is saved.` : Number(p.monthly_sip) ? `Your plan: ${fmtMoney(p.monthly_sip)} a month.` : 'No monthly SIP is planned for this goal yet.'}</span>
      </form>
      {q.isError && <div className="mt-3"><Alert tone="error">{problemMessage(q.error)}</Alert></div>}
      {p.missing_nav > 0 && <p className="mt-2 text-xs text-warning">{p.missing_nav} fund(s) have no NAV yet and are left out of today's value.</p>}
    </Card>
  )
}

function Goals() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['projections'], queryFn: getProjections })
  const snap = useMutation({ mutationFn: saveSnapshot, onSuccess: () => qc.invalidateQueries({ queryKey: ['projection'] }) })
  const s = q.data
  if (q.isError) return <Alert tone="error">{problemMessage(q.error)}</Alert>
  if (s && s.count === 0) return <EmptyState icon={<Target className="h-6 w-6" />} title="No goals with a date yet" action={<Link to="/goals"><Button>Go to Goals & Buckets</Button></Link>}>Projections need a goal with a target amount and date. Open-ended buckets are not projected.</EmptyState>
  return (
    <div>
      {s && (<>
        <div className="mb-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Stat label="Needed (future money)" value={fmtCompact(s.totals.future_target)} sub="all dated goals, expected case" />
          <Stat label="Projected to have" value={fmtCompact(s.totals.projected_corpus)} />
          <Stat label="Wealth gap" value={fmtCompact(s.totals.wealth_gap)} tone={Number(s.totals.wealth_gap) > 0 ? 'bad' : 'ok'} sub={`${s.by_status.ON_TRACK} on track · ${s.by_status.NEEDS_ATTENTION} close · ${s.by_status.OFF_TRACK} off track`} />
          <Stat label="Extra to invest each month" value={fmtMoney(s.totals.extra_monthly)} sub={`Already planned: ${fmtMoney(s.totals.planned_monthly_sip)}`} />
        </div>
        <Alert tone="info">{s.label} Change the return and inflation assumptions on the Assumptions tab. Fixed deposits grow at their own rate and are assumed to be renewed at it.</Alert>
        <div className="my-4 flex flex-wrap items-center gap-3">
          <Button variant="secondary" icon={<Save className="h-4 w-4" />} loading={snap.isPending} onClick={() => snap.mutate()}>Save today's projections</Button>
          <span className="text-xs text-muted">{snap.data ? `Saved ${snap.data.saved} new, ${snap.data.skipped_identical} unchanged.` : 'Keeps a dated copy so you can see later whether the gap is shrinking. Saved copies are never edited.'}</span>
        </div>
        {snap.isError && <Alert tone="error">{problemMessage(snap.error)}</Alert>}
        {s.goals.map((g) => <GoalCard key={g.goal_id} g={g} />)}
      </>)}
    </div>
  )
}

function Assumptions() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['scenario-settings'], queryFn: getScenarioSettings })
  const [edit, setEdit] = useState<Record<string, { r: string; i: string }> | null>(null)
  const rows = edit ?? (q.data ? Object.fromEntries(SCENARIOS.map((s) => [s, { r: pct(q.data.scenarios[s].return), i: pct(q.data.scenarios[s].inflation_offset) }])) : null)
  const save = useMutation({
    mutationFn: () => putScenarioSettings(Object.fromEntries(SCENARIOS.map((s) => [s, { return: rate(rows![s].r), inflation_offset: rate(rows![s].i) }])) as never),
    onSuccess: () => { setEdit(null); qc.invalidateQueries({ queryKey: ['scenario-settings'] }); qc.invalidateQueries({ queryKey: ['projections'] }); qc.invalidateQueries({ queryKey: ['projection'] }) },
  })
  if (!rows) return null
  const change = (s: Scenario, k: 'r' | 'i', v: string) => setEdit({ ...rows, [s]: { ...rows[s], [k]: v } })
  return (
    <Card>
      <CardHeader title="Return and inflation assumptions" hint={q.data?.is_default ? 'These are starting values, not forecasts. Please set the ones you believe in.' : 'Your family assumptions. A goal can still override the return on its own page.'} />
      <div className="grid gap-4 sm:grid-cols-3">
        {SCENARIOS.map((s) => (
          <div key={s} className="rounded-lg border border-border p-4">
            <div className="mb-3 font-semibold">{SC_LABEL[s]}</div>
            <label className="mb-3 block text-sm"><span className="mb-1 block">Yearly return (%)</span><input className="field num" inputMode="decimal" value={rows[s].r} onChange={(e) => change(s, 'r', e.target.value)} /></label>
            <label className="block text-sm"><span className="mb-1 block">Inflation compared with the goal's own rate (percentage points)</span><input className="field num" inputMode="decimal" value={rows[s].i} onChange={(e) => change(s, 'i', e.target.value)} /></label>
          </div>
        ))}
      </div>
      <p className="mt-3 text-xs text-muted">A goal's own inflation rate is used for the Expected case. Cautious adds the difference shown, Hopeful subtracts it (so +1 and -1 give 7%, 6%, 5% for a 6% goal).</p>
      {save.isError && <div className="mt-3"><Alert tone="error">{problemMessage(save.error)}</Alert></div>}
      <div className="mt-4"><Button disabled={!edit} loading={save.isPending} onClick={() => save.mutate()}>Save assumptions</Button></div>
    </Card>
  )
}

type Mode = 'FD' | 'SIP' | 'LUMPSUM'
const MODES: { id: Mode; label: string; amount: string }[] = [{ id: 'FD', label: 'Fixed deposit', amount: 'Amount to deposit (₹)' }, { id: 'SIP', label: 'Monthly SIP', amount: 'Amount each month (₹)' }, { id: 'LUMPSUM', label: 'One-time investment', amount: 'Amount to invest (₹)' }]

function CalculatorTab() {
  const [mode, setMode] = useState<Mode>('FD')
  const [f, setF] = useState({ amount: '100000', rate: '7', years: '5', months: '0', compounding: 'quarterly', step: '0', inflation: '', compare: '12', target: '' })
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })
  const calc = useMutation({
    mutationFn: () => runCalculator({ mode, amount: f.amount, rate: f.rate, years: f.years || '0', extra_months: f.months || '0', compounding: f.compounding, step_up: mode === 'SIP' ? f.step || '0' : '0', inflation: f.inflation || null, compare_rate: f.compare || null, target: f.target || null }),
  })
  const r: CalcResult | undefined = calc.data
  const data = r?.path.map((p, i) => ({ year: p.year, invested: Number(p.invested), you: Number(p.value), compare: r.compare_path ? Number(r.compare_path[i].value) : undefined }))
  const cmpLabel = mode === 'FD' ? 'Mutual fund (assumed)' : 'Other return'
  return (
    <div className="grid gap-5 lg:grid-cols-5">
      <Card className="lg:col-span-2">
        <CardHeader title="What if…" hint="Works on the numbers you type. It does not use your portfolio." />
        <div className="mb-4 flex gap-1 rounded-lg bg-slate-100 p-1">{MODES.map((m) => <button key={m.id} type="button" onClick={() => setMode(m.id)} className={`flex-1 rounded-md px-2 py-1.5 text-sm font-medium ${mode === m.id ? 'bg-white shadow-sm' : 'text-muted'}`}>{m.label}</button>)}</div>
        <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); calc.mutate() }}>
          <label className="sm:col-span-2 text-sm"><span className="mb-1 block font-medium">{MODES.find((m) => m.id === mode)!.amount}</span><input className="field num" inputMode="decimal" value={f.amount} onChange={set('amount')} /></label>
          <label className="text-sm"><span className="mb-1 block font-medium">{mode === 'FD' ? 'FD interest rate (% a year)' : 'Expected return (% a year)'}</span><input className="field num" inputMode="decimal" value={f.rate} onChange={set('rate')} /></label>
          {mode === 'FD' ? <label className="text-sm"><span className="mb-1 block font-medium">Interest is added</span><select className="field" value={f.compounding} onChange={set('compounding')}>{Object.entries(COMPOUNDING).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            : mode === 'SIP' ? <label className="text-sm"><span className="mb-1 block font-medium">Raise SIP each year by (%)</span><input className="field num" inputMode="decimal" value={f.step} onChange={set('step')} /></label> : <div />}
          <label className="text-sm"><span className="mb-1 block font-medium">Years</span><input className="field num" inputMode="numeric" value={f.years} onChange={set('years')} /></label>
          <label className="text-sm"><span className="mb-1 block font-medium">Extra months</span><input className="field num" inputMode="numeric" value={f.months} onChange={set('months')} /></label>
          <label className="text-sm"><span className="mb-1 block font-medium">Compare with another return (%)</span><input className="field num" inputMode="decimal" value={f.compare} onChange={set('compare')} placeholder="optional" /></label>
          <label className="text-sm"><span className="mb-1 block font-medium">Inflation (% a year)</span><input className="field num" inputMode="decimal" value={f.inflation} onChange={set('inflation')} placeholder="optional" /></label>
          <label className="sm:col-span-2 text-sm"><span className="mb-1 block font-medium">Goal amount, to see the monthly SIP needed (₹)</span><input className="field num" inputMode="decimal" value={f.target} onChange={set('target')} placeholder="optional" /></label>
          {calc.isError && <div className="sm:col-span-2"><Alert tone="error">{problemMessage(calc.error)}</Alert></div>}
          <div className="sm:col-span-2"><Button type="submit" icon={<Calculator className="h-4 w-4" />} loading={calc.isPending}>Calculate</Button></div>
        </form>
      </Card>
      <div className="lg:col-span-3">
        {!r ? <EmptyState icon={<Calculator className="h-6 w-6" />} title="Enter your numbers and press Calculate">See what an FD, a monthly SIP or a one-time investment could grow to, side by side with another return.</EmptyState> : (<>
          <div className="mb-4 grid gap-4 sm:grid-cols-3">
            <Stat label="You put in" value={fmtMoney(r.primary.invested)} />
            <Stat label="It could grow to" value={fmtMoney(r.primary.maturity_value)} sub={r.primary.in_todays_money ? `${fmtMoney(r.primary.in_todays_money)} in today's money` : undefined} />
            <Stat label="Gain" value={fmtMoney(r.primary.gain)} tone="ok" sub={`${r.primary.gain_pct}% · ${pct(r.primary.effective_rate)}% effective a year`} />
          </div>
          {r.compare && <Alert tone="info" title={`${cmpLabel}: ${fmtMoney(r.compare.maturity_value)}`}>{Number(r.difference) >= 0 ? `That is ${fmtMoney(r.difference)} more than the first option.` : `That is ${fmtMoney(r.difference?.replace('-', ''))} less than the first option.`} A fixed return is a promise by the bank; a fund's return is only an assumption.</Alert>}
          {r.needed_monthly_sip && <Alert tone="info" title={`Monthly SIP needed for your goal: ${fmtMoney(r.needed_monthly_sip)}`}>On top of the amount above, at the first return you entered.</Alert>}
          <Card className="mt-4">
            <ResponsiveContainer width="100%" height={280}>
              <LineChart data={data} margin={{ left: 4, right: 12, top: 8 }}>
                <CartesianGrid stroke="#e3e8f0" vertical={false} />
                <XAxis dataKey="year" tickFormatter={(y: number) => `${y}y`} tick={{ fontSize: 12, fill: '#5b6678' }} axisLine={false} tickLine={false} />
                <YAxis tickFormatter={(v: number) => fmtCompact(String(Math.round(v)))} width={74} tick={{ fontSize: 12, fill: '#5b6678' }} axisLine={false} tickLine={false} />
                <Tooltip formatter={(v) => fmtMoney(String(Math.round(Number(v))))} labelFormatter={(y) => `After ${y} years`} />
                <Legend verticalAlign="top" align="right" height={28} iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
                <Line isAnimationActive={false} dataKey="invested" name="You put in" stroke="#8a95a8" strokeDasharray="5 4" strokeWidth={2} dot={false} />
                <Line isAnimationActive={false} dataKey="you" name={MODES.find((m) => m.id === mode)!.label} stroke="#0d6e66" strokeWidth={2.5} dot={false} />
                {r.compare && <Line isAnimationActive={false} dataKey="compare" name={cmpLabel} stroke="#6366f1" strokeWidth={2.5} dot={false} />}
              </LineChart>
            </ResponsiveContainer>
          </Card>
          <p className="mt-3 text-xs text-muted">{r.label}</p>
        </>)}
      </div>
    </div>
  )
}

const TABS = [{ id: 'goals', label: 'My goals' }, { id: 'calc', label: 'Calculator' }, { id: 'assume', label: 'Assumptions' }] as const

export function WealthGap() {
  const [tab, setTab] = useState<(typeof TABS)[number]['id']>('goals')
  return (
    <div>
      <PageHeader title="Wealth Gap Analyzer" subtitle="Will your goals be reached? See the shortfall and the monthly SIP that would close it. These are estimates, not predictions." />
      <div className="mb-5 flex gap-1 border-b border-border">{TABS.map((t) => <button key={t.id} type="button" onClick={() => setTab(t.id)} className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium ${tab === t.id ? 'border-primary text-primary' : 'border-transparent text-muted hover:text-foreground'}`}>{t.label}</button>)}</div>
      {tab === 'goals' && <Goals />}
      {tab === 'calc' && <CalculatorTab />}
      {tab === 'assume' && <Assumptions />}
    </div>
  )
}
