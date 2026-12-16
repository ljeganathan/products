import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, ChevronDown, ChevronUp, Layers, Pencil, Plus, Target } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { archiveGoal, CATEGORIES, createGoal, getGoal, getGoals, updateGoal, type Goal } from '@/lib/goalsApi'
import { fmtDate, fmtDecimal, fmtMoney, fmtUnits, signTone } from '@/lib/format'
import { problemMessage } from '@/lib/importsApi'
import { getMembers } from '@/lib/portfolioApi'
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

function GoalCard({ g, onEdit }: { g: Goal; onEdit: () => void }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const detail = useQuery({ queryKey: ['goal', g.id], queryFn: () => getGoal(g.id), enabled: open })
  const archive = useMutation({ mutationFn: () => archiveGoal(g.id), onSuccess: () => qc.invalidateQueries({ queryKey: ['goals'] }) })
  const pct = g.progress_pct ? Math.min(100, Number(g.progress_pct)) : 0
  const funds = detail.data?.funds ?? []
  const isOpen = g.kind === 'OPEN'
  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2"><h3 className="text-lg font-semibold">{g.name}</h3><Badge>{label(g.category)}</Badge>{g.status === 'ACHIEVED' && <Badge tone="ok">Achieved</Badge>}</div>
          <p className="mt-0.5 text-sm text-muted">
            {isOpen ? <>No end date{g.target.amount_today && <> · you would like to reach {fmtMoney(g.target.amount_today)}</>}</> : <>
              Target {fmtMoney(g.target.amount_today)} <span className="text-xs">(today's money)</span> by {fmtDate(g.target.date)}
              {g.overdue ? <span className="ml-2 font-semibold text-danger">Overdue</span> : g.days_left != null && <span className="ml-2">· {Math.round(g.days_left / 365.25 * 10) / 10} years left</span>}
            </>}
          </p>
        </div>
        <div className="text-right"><div className="num text-xl font-bold">{fmtMoney(g.allocated_value)}</div><div className="text-xs text-muted">{isOpen ? 'current value' : 'set aside now'}</div></div>
      </div>
      {isOpen && (
        <dl className="mt-4 grid gap-3 sm:grid-cols-3">
          <div><dt className="text-xs font-semibold uppercase text-muted">Invested (approx.)</dt><dd className="num mt-1 text-lg font-bold">{fmtMoney(g.invested)}</dd></div>
          <div><dt className="text-xs font-semibold uppercase text-muted">Gain</dt><dd className={`num mt-1 text-lg font-bold ${signTone(g.gain) === 'bad' ? 'text-danger' : signTone(g.gain) === 'ok' ? 'text-success' : ''}`}>{fmtMoney(g.gain)}{g.gain_pct && <span className="ml-1 text-sm">({fmtDecimal(g.gain_pct, 2)}%)</span>}</dd></div>
          <div><dt className="text-xs font-semibold uppercase text-muted">Share of your portfolio</dt><dd className="num mt-1 text-lg font-bold">{g.portfolio_share_pct == null ? '—' : `${fmtDecimal(g.portfolio_share_pct, 1)}%`}</dd></div>
        </dl>
      )}
      {isOpen && g.funds_without_cost > 0 && <p className="mt-1 text-xs text-muted">{g.funds_without_cost} fund(s) have no up-to-date cost on the statement, so they are left out of invested and gain.</p>}
      {g.target.amount_today && (
        <div className="mt-4">
          <div className="mb-1 flex justify-between text-xs"><span className="font-medium">Progress towards {isOpen ? 'your amount' : 'target'}</span><span className="num font-semibold">{fmtDecimal(g.progress_pct, 1)}%</span></div>
          <div className="h-2.5 overflow-hidden rounded-full bg-slate-200"><div className="h-full rounded-full bg-primary" style={{ width: `${pct}%` }} /></div>
          {!isOpen && <p className="mt-1.5 text-xs text-muted">Compared with today's-money target only. What it needs to grow by the due date is worked out in the Wealth Gap analyser (a later phase).</p>}
        </div>
      )}
      {!!g.fixed_deposits?.length && (
        <div className="mt-3 overflow-x-auto rounded-lg border border-border">
          <div className="flex items-center justify-between border-b border-border bg-slate-50 px-3 py-2 text-xs font-semibold uppercase tracking-wide text-muted"><span>Fixed deposit investments</span><Link className="normal-case text-primary underline" to="/fixed-deposits">Manage</Link></div>
          <table className="tbl"><thead><tr><th>Deposit</th><th className="r">Rate</th><th className="r">Deposited</th><th className="r">Worth today</th><th>Matures</th></tr></thead>
            <tbody>{g.fixed_deposits.map((d) => (
              <tr key={d.id}><td>{d.label || d.bank}{d.label && <span className="text-xs text-muted"> · {d.bank}</span>}</td><td className="r num">{Number((Number(d.interest_rate) * 100).toFixed(2))}%</td><td className="r num">{fmtMoney(d.principal)}</td><td className="r num font-medium">{fmtMoney(d.value_today)}</td><td>{d.state === 'MATURED' ? <Badge tone="warn">Matured</Badge> : fmtDate(d.maturity_date)}</td></tr>
            ))}</tbody></table>
        </div>
      )}
      <MixTable g={g} />
      {g.has_pending_decision && <Alert tone="warning" className="mt-3" title="A decision is waiting">After a redemption, some units still need a goal to bear them, so this value is provisional. <Link className="font-semibold text-primary underline" to="/goal-allocation">Decide now</Link></Alert>}
      {g.missing_nav > 0 && <Alert tone="warning" className="mt-3">{g.missing_nav} fund(s) have no NAV yet, so this value is understated. Update NAVs under Integrations.</Alert>}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Link to={`/goal-allocation?goal=${g.id}`}><Button size="sm" variant="primary" icon={<Layers className="size-4" />}>Allocate units</Button></Link>
        <Button size="sm" icon={<Pencil className="size-4" />} onClick={onEdit}>Edit</Button>
        <Button size="sm" icon={open ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />} onClick={() => setOpen(!open)}>{open ? 'Hide funds' : 'Show funds'}</Button>
        <Button size="sm" variant="danger" icon={<Archive className="size-4" />} loading={archive.isPending} onClick={() => archive.mutate()}>Archive</Button>
      </div>
      {archive.isError && <Alert tone="error" className="mt-3">{problemMessage(archive.error)}</Alert>}
      {open && (
        <div className="mt-4 overflow-x-auto rounded-lg border border-border">
          {detail.isLoading ? <p className="p-4 text-sm text-muted">Loading…</p> : funds.length === 0 ? <p className="p-4 text-sm text-muted">No units are set aside for this goal yet.</p> : (
            <table className="tbl"><thead><tr><th>Fund</th><th>Member</th><th className="r">Units</th><th className="r">Share of holding</th><th className="r">Value</th></tr></thead>
              <tbody>{funds.map((f) => (
                <tr key={f.holding_id}><td className="max-w-xs truncate" title={f.scheme}>{f.scheme}</td><td>{f.member}</td><td className="r num">{fmtUnits(f.units)}</td><td className="r num">{fmtDecimal(f.share_of_holding_pct, 1)}%</td><td className="r num">{fmtMoney(f.value)}</td></tr>
              ))}
</tbody></table>
          )}
        </div>
      )}
    </Card>
  )
}

export function Goals() {
  const { data, isLoading, error } = useQuery({ queryKey: ['goals'], queryFn: getGoals })
  const [form, setForm] = useState<'TARGET' | 'OPEN' | string | null>(null)
  const goals = data?.items ?? []
  const s = data?.summary
  const editing = goals.find((g) => g.id === form)
  return (
    <div className="max-w-5xl">
      <PageHeader title="Goals & buckets" subtitle="Label the funds you already own by purpose: goals with a date, or open-ended buckets such as savings for your parents."
        action={<div className="flex gap-2"><Button icon={<Plus className="size-4" />} onClick={() => setForm('OPEN')}>New bucket</Button><Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setForm('TARGET')}>New goal</Button></div>} />
      {error && <Alert tone="error">{problemMessage(error)}</Alert>}
      {s && s.goals > 0 && (
        <div className="mb-5 grid gap-4 sm:grid-cols-3">
          <Stat label="Goals / buckets" value={`${s.dated} / ${s.open}`} icon={<Target className="size-4" />} />
          <Stat label="Combined goal target" value={fmtMoney(s.target_today)} sub="dated goals, in today's money" />
          <Stat label="Set aside now" value={fmtMoney(s.allocated_value)} sub="goals and buckets, units × latest NAV" />
        </div>
      )}
      {s && s.needs_decision > 0 && <Alert tone="warning" className="mb-5" title={`${s.needs_decision} item(s) need a decision`}>A redemption left units unassigned. <Link className="font-semibold text-primary underline" to="/goal-allocation">Review</Link></Alert>}
      {(form === 'TARGET' || form === 'OPEN') && <GoalForm key={form} newKind={form} onDone={() => setForm(null)} />}
      {editing && <GoalForm key={editing.id} goal={editing} newKind={editing.kind} onDone={() => setForm(null)} />}
      {isLoading ? <p className="text-sm text-muted">Loading…</p> : goals.length === 0 && !form ? (
        <Card><EmptyState icon={<Target className="size-6" />} title="Nothing set up yet" action={<div className="flex gap-2"><Button variant="primary" onClick={() => setForm('TARGET')}>Create a goal</Button><Button onClick={() => setForm('OPEN')}>Create a bucket</Button></div>}>
          A goal has an amount and a date. A bucket only has a purpose. Your units stay in "General" until you set some aside.</EmptyState></Card>
      ) : (
        <div className="space-y-6">
          {([['TARGET', 'Goals with a date'], ['OPEN', 'Open-ended buckets']] as const).map(([kind, title]) => {
            const list = goals.filter((g) => g.kind === kind)
            return list.length === 0 ? null : (
              <section key={kind}><h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-muted">{title}</h2>
                <div className="space-y-4">{list.map((g) => <GoalCard key={g.id} g={g} onEdit={() => setForm(g.id)} />)}</div></section>
            )
          })}
        </div>
      )}
    </div>
  )
}
