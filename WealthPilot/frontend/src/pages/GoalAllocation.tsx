import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, History, Scale, SlidersHorizontal } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader } from '@/components/ui/kit'
import {
  GENERAL, getGoals, getHoldingRows, getHoldingSplit, getPending, getPolicy, moveUnits, resolvePending, resplit, saveSplitRule, setPolicy,
  type HoldingSplit,
} from '@/lib/goalsApi'
import { fmtDate, fmtDecimal, fmtUnits } from '@/lib/format'
import { problemMessage } from '@/lib/importsApi'

const COLORS = ['#0d6e66', '#3b82f6', '#f59e0b', '#a855f7', '#ef4444', '#14b8a6', '#84cc16']
const EVENT: Record<string, string> = {
  BASELINE: 'Starting balance', ALLOCATE: 'Set aside', TRANSFER: 'Moved', RELEASE: 'Released', RESPLIT: 'Re-split', AUTO_ON_PURCHASE: 'New units',
  AUTO_ON_REDEMPTION: 'Redemption', PENDING_CREATED: 'Decision needed', PENDING_RESOLVED: 'Decision made', REVERSAL: 'Undone (import rolled back)',
}

function SplitBar({ s }: { s: HoldingSplit }) {
  const total = Number(s.units) || 1
  const parts = [...s.goals.map((g, i) => ({ name: g.name, units: g.units, color: COLORS[(i + 1) % COLORS.length] })), { name: 'General', units: s.general.units, color: '#94a3b8' }]
  return (
    <div>
      <div className="flex h-4 overflow-hidden rounded-full bg-slate-200">
        {parts.filter((p) => Number(p.units) > 0).map((p) => <div key={p.name} title={`${p.name}: ${fmtUnits(p.units)} units`} style={{ width: `${(Number(p.units) / total) * 100}%`, background: p.color }} />)}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {parts.map((p) => <span key={p.name} className="inline-flex items-center gap-1.5"><span className="size-2.5 rounded-full" style={{ background: p.color }} />{p.name}</span>)}
      </div>
    </div>
  )
}

function PendingCard({ item }: { item: { holding_id: string; scheme: string; units: string; since: string; split: HoldingSplit } }) {
  const qc = useQueryClient()
  const [vals, setVals] = useState<Record<string, string>>({})
  const buckets = [...item.split.goals.map((g) => ({ key: g.goal_id, name: g.name, units: g.units })), { key: GENERAL, name: 'General', units: item.split.general.units }].filter((b) => Number(b.units) > 0)
  const total = Object.values(vals).reduce((a, v) => a + (Number(v) || 0), 0)
  const left = Number(item.units) - total
  const save = useMutation({
    mutationFn: () => resolvePending(item.holding_id, Object.entries(vals).filter(([, v]) => Number(v) > 0).map(([k, v]) => (k === GENERAL ? { bucket: GENERAL, units: v } : { bucket: 'GOAL', goal_id: k, units: v }))),
    onSuccess: () => { setVals({}); qc.invalidateQueries() },
  })
  return (
    <Card className="border-warning/40 bg-warning-soft/40">
      <CardHeader title="Which goal bears this redemption?" hint={<>A redemption in <b>{item.scheme}</b> was larger than the units in General. <span className="num font-semibold">{fmtUnits(item.units)}</span> units still need to come out of a bucket. Until you decide, goal values are provisional.</>} />
      <div className="grid gap-3 sm:grid-cols-2">
        {buckets.map((b) => (
          <label key={b.key} className="rounded-lg border border-border bg-white p-3">
            <span className="flex justify-between text-sm font-medium"><span>{b.name}</span><span className="num text-muted">has {fmtUnits(b.units)}</span></span>
            <input className="field num mt-2" inputMode="decimal" placeholder="Units to take" value={vals[b.key] ?? ''} onChange={(e) => setVals({ ...vals, [b.key]: e.target.value })} />
          </label>
        ))}
      </div>
      <p className="mt-3 text-sm">Assigned <span className="num font-semibold">{fmtDecimal(String(total), 3)}</span> of <span className="num font-semibold">{fmtUnits(item.units)}</span> units{left > 0.0000005 ? ` · ${fmtDecimal(String(left), 3)} still open` : ''}</p>
      {save.isError && <Alert tone="error" className="mt-3">{problemMessage(save.error)}</Alert>}
      <Button className="mt-3" variant="primary" loading={save.isPending} disabled={total <= 0 || left < -0.0000005} onClick={() => save.mutate()}>Confirm decision</Button>
    </Card>
  )
}

function HoldingPanel({ holdingId, preGoal }: { holdingId: string; preGoal: string }) {
  const qc = useQueryClient()
  const split = useQuery({ queryKey: ['hsplit', holdingId], queryFn: () => getHoldingSplit(holdingId) })
  const goals = useQuery({ queryKey: ['goals'], queryFn: getGoals })
  const [from, setFrom] = useState(GENERAL)
  const [to, setTo] = useState(preGoal)
  const [mode, setMode] = useState<'units' | 'percent'>('percent')
  const [amount, setAmount] = useState('')
  const [rule, setRule] = useState<Record<string, string> | null>(null)
  const refresh = () => qc.invalidateQueries()
  const move = useMutation({ mutationFn: () => moveUnits({ holding_id: holdingId, from, to, [mode]: amount }), onSuccess: () => { setAmount(''); refresh() } })
  const s = split.data
  const activeGoals = (goals.data?.items ?? []).filter((g) => g.status === 'ACTIVE')
  const keys = [GENERAL, ...activeGoals.map((g) => g.id)]
  const nameOf = (k: string) => (k === GENERAL ? 'General' : goals.data?.items.find((g) => g.id === k)?.name ?? 'Goal')
  const have = (k: string) => (!s ? '0' : k === GENERAL ? s.general.units : s.goals.find((g) => g.goal_id === k)?.units ?? '0')
  const ruleVals = rule ?? Object.fromEntries(keys.map((k) => [k, s?.split_rule?.[k] ? String(Number(s.split_rule[k])) : '']))
  const ruleSum = keys.reduce((a, k) => a + (Number(ruleVals[k]) || 0), 0)
  const rulePayload = () => keys.filter((k) => Number(ruleVals[k]) > 0).map((k) => (k === GENERAL ? { bucket: GENERAL, percent: ruleVals[k] } : { bucket: 'GOAL', goal_id: k, percent: ruleVals[k] }))
  const saveRule = useMutation({ mutationFn: (clear: boolean) => saveSplitRule(holdingId, clear ? null : rulePayload()), onSuccess: () => { setRule(null); refresh() } })
  const rs = useMutation({ mutationFn: () => resplit(holdingId), onSuccess: refresh })
  if (!s) return <Card><p className="text-sm text-muted">Loading…</p></Card>
  const sameBucket = from === to
  const canMove = Number(amount) > 0 && !sameBucket && !!to
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="How these units are split" hint={<><span className="num font-semibold">{fmtUnits(s.units)}</span> units in total</>} />
        <SplitBar s={s} />
        <table className="tbl mt-4"><thead><tr><th>Bucket</th><th className="r">Units</th><th className="r">Share</th></tr></thead><tbody>
          {s.goals.map((g) => <tr key={g.goal_id}><td>{g.name}{g.status !== 'ACTIVE' && <Badge className="ml-2">{g.status.toLowerCase()}</Badge>}</td><td className="r num">{fmtUnits(g.units)}</td><td className="r num">{fmtDecimal(g.percent, 2)}%</td></tr>)}
          <tr><td>General <span className="text-xs text-muted">(not set aside for a goal)</span></td><td className="r num">{fmtUnits(s.general.units)}</td><td className="r num">{fmtDecimal(s.general.percent, 2)}%</td></tr>
          {s.pending && <tr className="bg-warning-soft"><td>Waiting for your decision</td><td className="r num">−{fmtUnits(s.pending.units)}</td><td /></tr>}
        </tbody></table>
        {!s.balanced && <Alert tone="error" className="mt-3">These buckets do not add up to the holding's units. Please report this.</Alert>}
      </Card>

      <Card>
        <CardHeader title="Move units" hint="Set units aside for a goal, move them between goals, or release them back to General." />
        <div className="grid gap-3 sm:grid-cols-[1fr_auto_1fr]">
          <label><span className="mb-1 block text-sm font-medium">From</span>
            <select className="field" value={from} onChange={(e) => setFrom(e.target.value)}>{keys.map((k) => <option key={k} value={k}>{nameOf(k)} ({fmtUnits(have(k))})</option>)}</select></label>
          <ArrowRight className="mt-8 hidden size-5 text-muted sm:block" />
          <label><span className="mb-1 block text-sm font-medium">To</span>
            <select className="field" value={to} onChange={(e) => setTo(e.target.value)}><option value="">Choose…</option>{keys.map((k) => <option key={k} value={k}>{nameOf(k)}</option>)}</select></label>
        </div>
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <div className="inline-flex overflow-hidden rounded-lg border border-border-strong text-sm font-semibold">
            {(['percent', 'units'] as const).map((m) => <button key={m} type="button" className={`px-3 py-2 ${mode === m ? 'bg-primary text-white' : 'bg-white hover:bg-slate-50'}`} onClick={() => { setMode(m); setAmount('') }}>{m === 'percent' ? '% of holding' : 'Units'}</button>)}
          </div>
          <label className="w-40"><span className="sr-only">Amount</span><input className="field num" inputMode="decimal" value={amount} placeholder={mode === 'percent' ? 'e.g. 40' : 'e.g. 125.5'} onChange={(e) => setAmount(e.target.value)} /></label>
          <Button variant="primary" loading={move.isPending} disabled={!canMove} onClick={() => move.mutate()}>Move</Button>
        </div>
        {sameBucket && <p className="mt-2 text-xs text-danger">Choose two different buckets.</p>}
        {move.isError && <Alert tone="error" className="mt-3">{problemMessage(move.error)}</Alert>}
      </Card>

      <Card>
        <CardHeader title="Rule for new units" hint="When you buy more of this fund, how should the new units be split? It never changes units you already hold." />
        <div className="grid gap-3 sm:grid-cols-2">
          {keys.map((k) => (
            <label key={k} className="flex items-center justify-between gap-3 rounded-lg border border-border p-2.5 pl-3 text-sm"><span className="font-medium">{nameOf(k)}</span>
              <span className="flex items-center gap-1.5"><input className="field num w-24 text-right" inputMode="decimal" value={ruleVals[k] ?? ''} placeholder="0" onChange={(e) => setRule({ ...ruleVals, [k]: e.target.value })} />%</span></label>
          ))}
        </div>
        <p className={`mt-2 text-sm ${ruleSum === 100 ? 'text-success' : 'text-muted'}`}>Total: <span className="num font-semibold">{ruleSum}%</span>{ruleSum !== 100 && ruleSum > 0 ? ' (must be 100%)' : ''}</p>
        {(saveRule.isError || rs.isError) && <Alert tone="error" className="mt-3">{problemMessage(saveRule.error ?? rs.error)}</Alert>}
        <div className="mt-3 flex flex-wrap gap-2">
          <Button variant="primary" loading={saveRule.isPending} disabled={ruleSum !== 100} onClick={() => saveRule.mutate(false)}>Save rule</Button>
          <Button disabled={!s.split_rule} onClick={() => saveRule.mutate(true)}>Clear rule</Button>
          <Button disabled={!s.split_rule || !!s.pending} loading={rs.isPending} title="Re-split every unit of this fund to match the saved rule" onClick={() => rs.mutate()}>Apply rule to all units now</Button>
        </div>
      </Card>

      <Card>
        <CardHeader title="Recent changes" hint="Every movement is recorded and can't be edited." action={<History className="size-4 text-muted" />} />
        <ul className="divide-y divide-border text-sm">
          {(s.history ?? []).slice(0, 12).map((h) => (
            <li key={h.seq} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span><span className="font-medium">{EVENT[h.event] ?? h.event}</span> <span className="text-muted">{h.from ?? '—'} → {h.to ?? '—'}</span></span>
              <span className="num text-muted">{fmtUnits(h.units)} units · {fmtDate(h.at)}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  )
}

export function GoalAllocation() {
  const qc = useQueryClient()
  const [params] = useSearchParams()
  const preGoal = params.get('goal') ?? ''
  const rows = useQuery({ queryKey: ['alloc-rows'], queryFn: getHoldingRows })
  const pending = useQuery({ queryKey: ['alloc-pending'], queryFn: getPending })
  const policy = useQuery({ queryKey: ['alloc-policy'], queryFn: getPolicy })
  const goals = useQuery({ queryKey: ['goals'], queryFn: getGoals })
  const [picked, setPicked] = useState('')
  const setPol = useMutation({ mutationFn: setPolicy, onSuccess: () => qc.invalidateQueries() })
  const items = rows.data ?? []
  const sel = picked || items[0]?.holding_id || ''

  if (!rows.isLoading && items.length === 0) {
    return (<div className="max-w-3xl"><PageHeader title="Goal Allocation" /><Card><EmptyState icon={<Scale className="size-6" />} title="No holdings to allocate yet">Import a statement first, then come back to set units aside for your goals.</EmptyState></Card></div>)
  }
  const noGoals = goals.data && goals.data.items.filter((g) => g.status === 'ACTIVE').length === 0
  return (
    <div className="max-w-6xl">
      <PageHeader title="Goal Allocation" subtitle="Choose which of your fund units belong to which goal. You are not buying or selling anything: this only labels units you already own." />
      <p className="mb-4 text-sm text-muted">Fixed deposits are not split into units. Assign a whole deposit to a goal or bucket on the <Link to="/fixed-deposits" className="font-semibold text-primary underline">Fixed Deposits</Link> page.</p>
      {noGoals && <Alert tone="info" className="mb-5" title="Create a goal or bucket first">You need at least one before you can set units aside. <Link className="font-semibold text-primary underline" to="/goals">Go to Goals</Link></Alert>}
      <div className="mb-5 space-y-4">{pending.data?.map((p) => <PendingCard key={p.holding_id} item={p} />)}</div>
      <div className="grid gap-5 lg:grid-cols-[minmax(0,6fr)_minmax(0,7fr)]">
        <Card className="h-fit p-0">
          <div className="p-5 pb-3"><CardHeader title="Your funds" hint="Pick one to see and change its split." /></div>
          <div className="overflow-x-auto"><table className="tbl"><thead><tr><th>Fund</th><th className="r">Units</th><th className="r">In goals</th></tr></thead><tbody>
            {items.map((r) => (
              <tr key={r.holding_id} onClick={() => setPicked(r.holding_id)} className={`cursor-pointer ${sel === r.holding_id ? 'bg-primary-soft' : ''}`}>
                <td className="max-w-[14rem]"><div className="truncate font-medium" title={r.scheme}>{r.scheme}</div><div className="text-xs text-muted">Folio {r.folio_masked}{Number(r.pending) > 0 && <Badge tone="warn" className="ml-2">decision needed</Badge>}</div></td>
                <td className="r num">{fmtUnits(r.units)}</td><td className="r num">{fmtUnits(r.in_goals)}</td>
              </tr>
            ))}
          </tbody></table></div>
        </Card>
        <div className="space-y-4">
          {sel && <HoldingPanel key={sel} holdingId={sel} preGoal={preGoal} />}
          <Card>
            <CardHeader title="When you redeem or switch out" hint="If you sell units, which buckets should lose them?" action={<SlidersHorizontal className="size-4 text-muted" />} />
            <div className="space-y-2">
              {policy.data?.options.map((o) => (
                <label key={o.rule} className={`flex cursor-pointer gap-3 rounded-lg border p-3 ${policy.data?.rule === o.rule ? 'border-primary bg-primary-soft' : 'border-border hover:bg-slate-50'}`}>
                  <input type="radio" name="policy" className="mt-1 accent-[#0d6e66]" checked={policy.data?.rule === o.rule} disabled={setPol.isPending || o.rule === 'NAMED_GOAL_ORDER'} onChange={() => setPol.mutate(o.rule)} />
                  <span><span className="block text-sm font-semibold">{o.label}{o.rule === 'NAMED_GOAL_ORDER' && <Badge className="ml-2">coming soon</Badge>}</span><span className="text-[13px] text-muted">{o.detail}</span></span>
                </label>
              ))}
            </div>
            {setPol.isError && <Alert tone="error" className="mt-3">{problemMessage(setPol.error)}</Alert>}
            <p className="mt-3 text-xs text-muted">Applies to future redemptions only. Each past movement keeps the rule that was in force at the time.</p>
          </Card>
        </div>
      </div>
    </div>
  )
}
