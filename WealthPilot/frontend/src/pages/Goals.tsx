import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, CalendarClock, ChevronDown, ChevronUp, GraduationCap, Heart, House, Layers, PiggyBank, Pencil, Plus, ShieldPlus, Sunset, Target, type LucideIcon } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { FilterBar } from '@/components/FilterBar'
import { NO_FILTER, type Filters } from '@/lib/filters'
import { YearlyReturn } from '@/components/YearlyReturn'
import { getSips } from '@/lib/sipApi'
import { useMe } from '@/app/useMe'
import { archiveGoal, CATEGORIES, createGoal, getGoal, getGoals, updateGoal, type Goal } from '@/lib/goalsApi'
import { fmtCompact, fmtDate, fmtDecimal, fmtMoney, fmtPct, fmtUnits, signTone } from '@/lib/format'
import { problemMessage } from '@/lib/importsApi'
import { getMembers, getOverview } from '@/lib/portfolioApi'
import { CLASS_COLOR, CLASS_LABEL } from '@/lib/assetClass'

const pctToRate = (p: string) => (Number(p) / 100).toFixed(6)
const rateToPct = (r: string | null) => (r == null ? '6' : String(Number((Number(r) * 100).toFixed(4))))
const label = (c: string) => c.charAt(0) + c.slice(1).toLowerCase()
const CLASSES = Object.keys(CLASS_LABEL)

function GoalForm({ goal, newKind, onDone }: { goal?: Goal; newKind: 'TARGET' | 'OPEN'; onDone: () => void }) {
  const qc = useQueryClient()
  const members = useQuery({ queryKey: ['members'], queryFn: getMembers })
  const [f, setF] = useState({
    name: goal?.name ?? '', category: goal?.category ?? (newKind === 'OPEN' ? 'OTHER' : 'EDUCATION'), amount: goal?.target.amount_today?.replace(/\.00$/, '') ?? '', date: goal?.target.date ?? '',
    inflation: rateToPct(goal?.target.inflation_rate ?? null), sip: goal?.target.planned_monthly_sip?.replace(/\.00$/, '') ?? '', owner: goal?.owner_member_id ?? '', priority: String(goal?.priority ?? 3),
  })
  const open = (goal?.kind ?? newKind) === 'OPEN'
  const [mix, setMix] = useState<Record<string, string>>(() => Object.fromEntries(Object.entries(goal?.planned_mix ?? {}).map(([k, v]) => [k, String(Number(v))])))
  const mixSum = CLASSES.reduce((a, c) => a + (Number(mix[c]) || 0), 0)
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = { name: f.name, category: f.category, target_amount_today: f.amount || null, priority: Number(f.priority), planned_mix: Object.fromEntries(Object.entries(mix).filter(([, v]) => Number(v) > 0)) }
      if (!open) Object.assign(body, { target_date: f.date, inflation_rate: pctToRate(f.inflation), planned_monthly_sip: f.sip || null })
      if (!goal) body.kind = newKind
      if (!goal && f.owner) body.owner_member_id = f.owner
      return goal ? updateGoal(goal.id, body) : createGoal(body)
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['goals'] }); onDone() },
  })
  const valid = f.name.trim() && (open ? f.amount === '' || Number(f.amount) > 0 : Number(f.amount) > 0 && f.date) && (mixSum === 0 || mixSum === 100)
  return (
    <Card className="mb-5 border-primary/30">
      <CardHeader title={goal ? `Edit "${goal.name}"` : open ? 'New savings bucket' : 'New goal'} hint={goal ? 'Changing the target saves a new version; the old one stays in the history.' : open ? 'Money with a purpose but no end date, such as savings for your parents. You decide later which fund units go into it.' : 'Describe what you are saving for. You decide later which fund units go towards it.'} />
      <form className="grid gap-4 sm:grid-cols-6" onSubmit={(e) => { e.preventDefault(); if (valid) save.mutate() }}>
        <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">{open ? 'Bucket name' : 'Goal name'}</span><input className="field" value={f.name} onChange={set('name')} placeholder={open ? 'e.g. Parents' : "e.g. Child's education"} maxLength={120} /></label>
        <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">Type</span>
          <select className="field" value={f.category} onChange={set('category')}>{CATEGORIES.map((c) => <option key={c} value={c}>{label(c)}</option>)}</select></label>
        <label className={open ? 'sm:col-span-6' : 'sm:col-span-2'}><span className="mb-1 block text-sm font-medium">{open ? 'Amount you would like to reach (₹, optional)' : "Target amount, in today's money (₹)"}</span><input className="field num" inputMode="decimal" value={f.amount} onChange={set('amount')} placeholder={open ? 'Leave empty if there is none' : '2500000'} /></label>
        {!open && <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Needed by</span><input className="field" type="date" value={f.date} onChange={set('date')} /></label>}
        {!open && <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Expected inflation (% a year)</span><input className="field num" inputMode="decimal" value={f.inflation} onChange={set('inflation')} /></label>}
        {!open && <label className="sm:col-span-6"><span className="mb-1 block text-sm font-medium">Monthly SIP you plan for this goal (₹, optional)</span><input className="field num" inputMode="decimal" value={f.sip} onChange={set('sip')} placeholder="Used by the Wealth Gap Analyzer" /></label>}
        <fieldset className="sm:col-span-6"><legend className="mb-1 text-sm font-medium">Planned mix <span className="font-normal text-muted">(optional: how you intend this money to be invested)</span></legend>
          <div className="grid gap-2 sm:grid-cols-5">
            {CLASSES.map((c) => <label key={c} className="flex items-center gap-2 text-sm"><span className="w-14 shrink-0">{CLASS_LABEL[c]}</span><input className="field num text-right" inputMode="decimal" placeholder="0" value={mix[c] ?? ''} onChange={(e) => setMix({ ...mix, [c]: e.target.value })} />%</label>)}
          </div>
          {mixSum > 0 && <p className={`mt-1 text-xs ${mixSum === 100 ? 'text-success' : 'text-danger'}`}>Total {mixSum}%{mixSum !== 100 ? ' (must be 100%)' : ''}</p>}
        </fieldset>
        {!goal && (
          <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">{open ? 'Whose is it? (optional)' : 'Whose goal? (optional)'}</span>
            <select className="field" value={f.owner} onChange={set('owner')}><option value="">Whole family</option>{members.data?.map((m) => <option key={m.id} value={m.id}>{m.display_name}</option>)}</select></label>
        )}
        <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">Priority (1 = most important)</span>
          <select className="field" value={f.priority} onChange={set('priority')}>{[1, 2, 3, 4, 5].map((p) => <option key={p} value={p}>{p}</option>)}</select></label>
        {save.isError && <div className="sm:col-span-6"><Alert tone="error">{problemMessage(save.error)}</Alert></div>}
        <div className="flex gap-2 sm:col-span-6">
          <Button type="submit" variant="primary" loading={save.isPending} disabled={!valid}>{goal ? 'Save changes' : open ? 'Create bucket' : 'Create goal'}</Button>
          <Button type="button" onClick={onDone}>Cancel</Button>
        </div>
      </form>
    </Card>
  )
}

function MixTable({ g }: { g: Goal }) {
  if (g.mix.length === 0) return null
  const planned = !!g.planned_mix
  return (
    <div className="mt-4 overflow-x-auto rounded-lg border border-border">
      <table className="tbl"><thead><tr><th>Invested in</th><th className="r">Value</th><th className="r">Actual</th>{planned && <><th className="r">Planned</th><th className="r">Difference</th></>}</tr></thead>
        <tbody>{g.mix.map((m) => (
          <tr key={m.asset_class}>
            <td><span className="mr-2 inline-block size-2.5 rounded-full" style={{ background: CLASS_COLOR[m.asset_class] }} />{CLASS_LABEL[m.asset_class]}</td>
            <td className="r num">{fmtMoney(m.value)}</td><td className="r num">{fmtDecimal(m.actual_pct, 1)}%</td>
            {planned && <><td className="r num">{fmtDecimal(m.planned_pct, 1)}%</td><td className="r num">{m.drift_pct == null ? '—' : `${Number(m.drift_pct) > 0 ? '+' : ''}${fmtDecimal(m.drift_pct, 1)} pts`}</td></>}
          </tr>
        ))}</tbody></table>
    </div>
  )
}

const LOOK: Record<string, { Icon: LucideIcon; tint: string }> = {
  EDUCATION: { Icon: GraduationCap, tint: 'bg-sky-100 text-sky-700' }, RETIREMENT: { Icon: Sunset, tint: 'bg-amber-100 text-amber-700' },
  HOME: { Icon: House, tint: 'bg-emerald-100 text-emerald-700' }, MARRIAGE: { Icon: Heart, tint: 'bg-rose-100 text-rose-700' },
  EMERGENCY: { Icon: ShieldPlus, tint: 'bg-red-100 text-red-700' }, OTHER: { Icon: PiggyBank, tint: 'bg-violet-100 text-violet-700' },
}
const yearsLeft = (days: number) => { const total = Math.round(days / 30.44); const y = Math.floor(total / 12); const m = total % 12; return [y ? `${y} yr` : '', m ? `${m} mo` : ''].filter(Boolean).join(' ') || `${days} days` }

function Metric({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return <div className="rounded-lg bg-slate-50 px-3 py-2.5" title={hint}><div className="text-[11px] font-semibold uppercase tracking-wide text-muted">{label}</div><div className="mt-1">{children}</div></div>
}

type Tab = 'funds' | 'deposits' | 'mix'

function GoalCard({ g, onEdit, sipMonthly, fdRate, canWrite }: { g: Goal; onEdit: () => void; sipMonthly?: string; fdRate?: string | null; canWrite: boolean }) {
  const qc = useQueryClient()
  const [tab, setTab] = useState<Tab | null>(null)
  const detail = useQuery({ queryKey: ['goal', g.id], queryFn: () => getGoal(g.id), enabled: tab === 'funds' })
  const archive = useMutation({ mutationFn: () => archiveGoal(g.id), onSuccess: () => qc.invalidateQueries({ queryKey: ['goals'] }) })
  const pct = g.progress_pct ? Math.min(100, Number(g.progress_pct)) : 0
  const isOpen = g.kind === 'OPEN'
  const { Icon, tint } = LOOK[g.category] ?? LOOK.OTHER
  const left = g.target.amount_today ? Math.max(0, Number(g.target.amount_today) - Number(g.allocated_value)) : null
  const accent = g.status === 'ACHIEVED' ? 'bg-success' : g.overdue ? 'bg-danger' : g.has_pending_decision || g.missing_nav > 0 ? 'bg-warning' : 'bg-primary'
  const tabs: [Tab, string, boolean][] = [['funds', 'Funds', true], ['deposits', `Deposits${g.fixed_deposits?.length ? ` (${g.fixed_deposits.length})` : ''}`, !!g.fixed_deposits?.length], ['mix', 'Mix', g.mix.length > 0]]
  const gainTone = signTone(g.gain) === 'bad' ? 'text-danger' : signTone(g.gain) === 'ok' ? 'text-success' : ''
  return (
    <Card className="overflow-hidden p-0">
      <div className={`h-1 ${accent}`} />
      <div className="p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <span className={`mt-0.5 grid size-10 shrink-0 place-items-center rounded-xl ${tint}`}><Icon className="size-5" /></span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2"><h3 className="text-lg font-semibold leading-tight">{g.name}</h3><Badge>{label(g.category)}</Badge>
                {g.status === 'ACHIEVED' && <Badge tone="ok">Achieved</Badge>}{g.overdue && <Badge tone="bad">Overdue</Badge>}</div>
              <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-sm text-muted">
                {isOpen ? <span>Open-ended bucket{g.target.amount_today && <> · wish: {fmtMoney(g.target.amount_today)}</>}</span> : <>
                  <span>Target {fmtMoney(g.target.amount_today)} <span className="text-xs">(today's money)</span></span>
                  <span className="inline-flex items-center gap-1"><CalendarClock className="size-3.5" />{fmtDate(g.target.date)}{!g.overdue && g.days_left != null && <> · {yearsLeft(g.days_left)} left</>}</span></>}
                {g.holder_names.length > 0 && <span>{g.holder_names.join(', ')}</span>}
              </p>
            </div>
          </div>
          <div className="text-right"><div className="num text-2xl font-bold leading-tight">{fmtMoney(g.allocated_value)}</div><div className="text-xs text-muted">{isOpen ? 'current value' : 'set aside now'}</div></div>
        </div>

        {g.target.amount_today && (
          <div className="mt-4">
            <div className="mb-1.5 flex items-center justify-between text-xs"><span className="font-medium">{fmtDecimal(g.progress_pct, 1)}% of {isOpen ? 'your amount' : 'the target'}</span>
              {left != null && left > 0 && <span className="text-muted">{fmtCompact(String(left))} to go</span>}</div>
            <div className="h-3 overflow-hidden rounded-full bg-slate-200"><div className={`h-full rounded-full ${g.status === 'ACHIEVED' ? 'bg-success' : 'bg-primary'}`} style={{ width: `${pct}%` }} /></div>
            {!isOpen && <p className="mt-1.5 text-xs text-muted">Against today's-money target only; growth to the due date is in the Wealth Gap analyser.</p>}
          </div>
        )}

        <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
          <Metric label="Invested" hint="Cost from your statements, plus deposits">{g.invested == null ? <span className="text-muted">—</span> : <span className="num font-semibold">{fmtMoney(g.invested)}</span>}</Metric>
          <Metric label="Absolute gain" hint="Value minus invested, ignoring time">{g.gain == null ? <span className="text-muted">—</span> : <><span className={`num font-semibold ${gainTone}`}>{fmtMoney(g.gain)}</span><div className="text-xs text-muted">{fmtPct(g.gain_pct)}</div></>}</Metric>
          <Metric label="Yearly (XIRR)" hint="Annualised from purchase dates. Approximate: uses the goal's share of each fund as it is today."><YearlyReturn xirr={g.xirr_pct} firstDate={g.first_investment} fdRate={fdRate} /></Metric>
          <Metric label="Monthly SIP" hint="New SIP money that is set to go into this goal">{sipMonthly ? <Link to="/sip" className="num font-semibold text-primary hover:underline">{fmtMoney(sipMonthly)}</Link> : <span className="text-muted">None</span>}</Metric>
          <Metric label="Share of portfolio">{g.portfolio_share_pct == null ? <span className="text-muted">—</span> : <span className="num font-semibold">{fmtDecimal(g.portfolio_share_pct, 1)}%</span>}</Metric>
        </div>
        {g.funds_without_cost > 0 && <p className="mt-2 text-xs text-muted">{g.funds_without_cost} fund(s) have no up-to-date cost on the statement, so they are left out of invested and gain.</p>}

        {g.has_pending_decision && <Alert tone="warning" className="mt-3" title="A decision is waiting">After a redemption, some units still need a goal to bear them, so this value is provisional. <Link className="font-semibold text-primary underline" to="/goal-allocation">Decide now</Link></Alert>}
        {g.missing_nav > 0 && <Alert tone="warning" className="mt-3">{g.missing_nav} fund(s) have no NAV yet, so this value is understated. Update NAVs under Integrations.</Alert>}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1 rounded-lg bg-slate-100 p-1" role="tablist">
            {tabs.filter(([, , show]) => show).map(([k, text]) => (
              <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(tab === k ? null : k)}
                className={`rounded-md px-3 py-1.5 text-sm font-medium transition ${tab === k ? 'bg-white text-foreground shadow-sm' : 'text-muted hover:text-foreground'}`}>{text}</button>
            ))}
            {tab && <button className="rounded-md px-2 text-muted hover:text-foreground" aria-label="Collapse details" onClick={() => setTab(null)}><ChevronUp className="size-4" /></button>}
            {!tab && <span className="flex items-center px-1 text-muted"><ChevronDown className="size-4" /></span>}
          </div>
          {canWrite && (
            <div className="flex flex-wrap items-center gap-2">
              <Link to={`/goal-allocation?goal=${g.id}`}><Button size="sm" variant="primary" icon={<Layers className="size-4" />}>Allocate units</Button></Link>
              <Button size="sm" icon={<Pencil className="size-4" />} onClick={onEdit}>Edit</Button>
              <Button size="sm" variant="ghost" icon={<Archive className="size-4" />} loading={archive.isPending} onClick={() => archive.mutate()} title="Archive this goal">Archive</Button>
            </div>
          )}
        </div>
        {archive.isError && <Alert tone="error" className="mt-3">{problemMessage(archive.error)}</Alert>}
      </div>

      {tab === 'funds' && (
        <div className="overflow-x-auto border-t border-border">
          {detail.isLoading ? <p className="p-4 text-sm text-muted">Loading…</p> : (detail.data?.funds ?? []).length === 0 ? <p className="p-4 text-sm text-muted">No fund units are set aside for this goal yet.</p> : (
            <table className="tbl"><thead><tr><th>Fund</th><th>Member</th><th className="r">Units</th><th className="r">Share of holding</th><th className="r">Value</th></tr></thead>
              <tbody>{(detail.data?.funds ?? []).map((f) => (
                <tr key={f.holding_id}><td className="max-w-xs truncate" title={f.scheme}>{f.scheme}</td><td>{f.member}</td><td className="r num">{fmtUnits(f.units)}</td><td className="r num">{fmtDecimal(f.share_of_holding_pct, 1)}%</td><td className="r num">{fmtMoney(f.value)}</td></tr>
              ))}</tbody></table>
          )}
        </div>
      )}
      {tab === 'deposits' && !!g.fixed_deposits?.length && (
        <div className="overflow-x-auto border-t border-border">
          <table className="tbl"><thead><tr><th>Deposit</th><th className="r">Rate</th><th className="r">Deposited</th><th className="r">Worth today</th><th>Matures</th></tr></thead>
            <tbody>{g.fixed_deposits.map((d) => (
              <tr key={d.id}><td>{d.label || d.bank}{d.label && <span className="text-xs text-muted"> · {d.bank}</span>}</td><td className="r num">{Number((Number(d.interest_rate) * 100).toFixed(2))}%</td><td className="r num">{fmtMoney(d.principal)}</td><td className="r num font-medium">{fmtMoney(d.value_today)}</td><td>{d.state === 'MATURED' ? <Badge tone="warn">Matured</Badge> : fmtDate(d.maturity_date)}</td></tr>
            ))}</tbody></table>
          <div className="border-t border-border px-4 py-2 text-right text-xs"><Link className="text-primary underline" to="/fixed-deposits">Manage fixed deposits</Link></div>
        </div>
      )}
      {tab === 'mix' && <div className="border-t border-border p-4 pt-0"><MixTable g={g} /></div>}
    </Card>
  )
}

const VIEWS = [['ALL', 'All'], ['TARGET', 'Goals with a date'], ['OPEN', 'Open buckets'], ['ATTENTION', 'Needs attention']] as const
type View = (typeof VIEWS)[number][0]

export function Goals() {
  const me = useMe()
  const { data, isLoading, error } = useQuery({ queryKey: ['goals'], queryFn: getGoals })
  const sips = useQuery({ queryKey: ['sips'], queryFn: getSips })
  const ov = useQuery({ queryKey: ['overview'], queryFn: getOverview })
  const [form, setForm] = useState<'TARGET' | 'OPEN' | string | null>(null)
  const [filters, setFilters] = useState<Filters>(NO_FILTER)
  const [view, setView] = useState<View>('ALL')
  const all = data?.items ?? []
  const s = data?.summary
  const editing = all.find((g) => g.id === form)
  const sipBy = new Map((sips.data?.totals.by_goal ?? []).filter((r) => r.goal_id).map((r) => [r.goal_id as string, r.monthly]))
  const attention = (g: Goal) => g.overdue || g.has_pending_decision || g.missing_nav > 0
  const goals = all.filter((g) => (!filters.member || g.member_ids.includes(filters.member)) && (!filters.platform || g.platform_ids.includes(filters.platform))
    && (view === 'ALL' || (view === 'ATTENTION' ? attention(g) : g.kind === view)))
  const totalSip = [...sipBy.values()].reduce((a, v) => a + Number(v), 0)
  const fdRate = ov.data?.fixed_deposits.avg_effective_rate_pct
  const count = (v: View) => all.filter((g) => (v === 'ALL' || (v === 'ATTENTION' ? attention(g) : g.kind === v))).length
  return (
    <div className="max-w-6xl">
      <PageHeader title="Goals & buckets" subtitle="Label the funds you already own by purpose: goals with a date, or open-ended buckets such as savings for your parents."
        action={me.can_write ? <div className="flex gap-2"><Button icon={<Plus className="size-4" />} onClick={() => setForm('OPEN')}>New bucket</Button><Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setForm('TARGET')}>New goal</Button></div> : undefined} />
      {error && <Alert tone="error">{problemMessage(error)}</Alert>}
      {s && s.goals > 0 && (
        <div className="mb-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Stat label="Goals / buckets" value={`${s.dated} / ${s.open}`} icon={<Target className="size-4" />} sub={s.needs_decision ? `${s.needs_decision} need a decision` : 'All in order'} tone={s.needs_decision ? 'warn' : undefined} />
          <Stat label="Combined goal target" value={fmtCompact(s.target_today)} sub="dated goals, in today's money" />
          <Stat label="Set aside now" value={fmtCompact(s.allocated_value)} sub="goals and buckets, units × latest NAV" />
          <Stat label="Monthly SIP into goals" value={totalSip ? fmtCompact(String(totalSip)) : '—'} sub={<Link to="/sip" className="text-primary hover:underline">Split by goal on SIP Management</Link>} />
        </div>
      )}
      {s && s.needs_decision > 0 && <Alert tone="warning" className="mb-5" title={`${s.needs_decision} item(s) need a decision`}>A redemption left units unassigned. <Link className="font-semibold text-primary underline" to="/goal-allocation">Review</Link></Alert>}
      {(form === 'TARGET' || form === 'OPEN') && <GoalForm key={form} newKind={form} onDone={() => setForm(null)} />}
      {editing && <GoalForm key={editing.id} goal={editing} newKind={editing.kind} onDone={() => setForm(null)} />}
      {all.length > 0 && (
        <>
          <div className="mb-3 flex flex-wrap gap-1 rounded-xl bg-slate-100 p-1" role="tablist">
            {VIEWS.map(([k, text]) => (
              <button key={k} role="tab" aria-selected={view === k} onClick={() => setView(k)}
                className={`rounded-lg px-3.5 py-1.5 text-sm font-medium transition ${view === k ? 'bg-white text-foreground shadow-sm' : 'text-muted hover:text-foreground'}`}>{text} <span className="ml-1 text-xs text-muted">{count(k)}</span></button>
            ))}
          </div>
          <FilterBar value={filters} onChange={setFilters} />
        </>
      )}
      {isLoading ? <p className="text-sm text-muted">Loading…</p> : all.length === 0 && !form ? (
        <Card><EmptyState icon={<Target className="size-6" />} title="Nothing set up yet" action={me.can_write ? <div className="flex gap-2"><Button variant="primary" onClick={() => setForm('TARGET')}>Create a goal</Button><Button onClick={() => setForm('OPEN')}>Create a bucket</Button></div> : undefined}>
          A goal has an amount and a date. A bucket only has a purpose. Your units stay in "General" until you set some aside.</EmptyState></Card>
      ) : goals.length === 0 && all.length > 0 ? (
        <Card><EmptyState icon={<Target className="size-6" />} title="Nothing matches these filters" action={<Button onClick={() => { setFilters(NO_FILTER); setView('ALL') }}>Clear filters</Button>}>Try another member, platform or view.</EmptyState></Card>
      ) : (
        <div className="grid gap-4 xl:grid-cols-1">{goals.map((g) => <GoalCard key={g.id} g={g} canWrite={me.can_write} sipMonthly={sipBy.get(g.id)} fdRate={fdRate} onEdit={() => setForm(g.id)} />)}</div>
      )}
    </div>
  )
}
