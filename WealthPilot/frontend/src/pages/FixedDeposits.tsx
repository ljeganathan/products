import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileUp, Landmark, Pencil, Plus, XCircle } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { fmtDate, fmtMoney } from '@/lib/format'
import { getGoals } from '@/lib/goalsApi'
import { problemMessage } from '@/lib/importsApi'
import { closeFD, COMPOUNDING, createFD, getFDs, updateFD, type FixedDeposit } from '@/lib/planApi'
import { getMembers } from '@/lib/portfolioApi'
import { FilterBar } from '@/components/FilterBar'
import { NO_FILTER, type Filters } from '@/lib/filters'

const pctToRate = (p: string) => (Number(p) / 100).toFixed(6)
const rateToPct = (r: string) => String(Number((Number(r) * 100).toFixed(4)))

function FDForm({ fd, onDone }: { fd?: FixedDeposit; onDone: () => void }) {
  const qc = useQueryClient()
  const members = useQuery({ queryKey: ['members'], queryFn: getMembers })
  const goals = useQuery({ queryKey: ['goals'], queryFn: getGoals })
  const [f, setF] = useState({
    bank: fd?.bank ?? '', label: fd?.label ?? '', member: fd?.member_id ?? '', goal: fd?.goal_id ?? '', principal: fd?.principal.replace(/\.00$/, '') ?? '',
    rate: fd ? rateToPct(fd.interest_rate) : '', compounding: fd?.compounding ?? 'quarterly', start: fd?.start_date ?? '', maturity: fd?.maturity_date ?? '',
    stated: fd?.maturity_amount_stated?.replace(/\.00$/, '') ?? '',
  })
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })
  const member = f.member || members.data?.[0]?.id || ''
  const save = useMutation({
    mutationFn: () => {
      const body = { bank: f.bank, label: f.label, member_id: member, goal_id: f.goal || null, principal: f.principal, interest_rate: pctToRate(f.rate), compounding: f.compounding, start_date: f.start, maturity_date: f.maturity, maturity_amount: f.stated || null }
      return fd ? updateFD(fd.id, body) : createFD(body)
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['fds'] }); qc.invalidateQueries({ queryKey: ['goals'] }); qc.invalidateQueries({ queryKey: ['projections'] }); onDone() },
  })
  const valid = f.bank.trim() && member && Number(f.principal) > 0 && f.rate !== '' && f.start && f.maturity > f.start
  return (
    <Card className="mb-5">
      <CardHeader title={fd ? `Edit ${fd.bank} deposit` : 'Add a fixed deposit'} hint="Type it in from your FD receipt. We do not store the account or receipt number. Interest is estimated and is before tax." />
      <form className="grid gap-4 sm:grid-cols-6" onSubmit={(e) => { e.preventDefault(); if (valid) save.mutate() }}>
        <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">Bank</span><input className="field" value={f.bank} onChange={set('bank')} placeholder="e.g. SBI" maxLength={80} /></label>
        <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">Nickname (optional)</span><input className="field" value={f.label} onChange={set('label')} placeholder="e.g. Parents' FD" maxLength={80} /></label>
        <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Amount deposited (₹)</span><input className="field num" inputMode="decimal" value={f.principal} onChange={set('principal')} placeholder="500000" /></label>
        <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Interest rate (% a year)</span><input className="field num" inputMode="decimal" value={f.rate} onChange={set('rate')} placeholder="7.10" /></label>
        <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Interest is added</span>
          <select className="field" value={f.compounding} onChange={set('compounding')}>{Object.entries(COMPOUNDING).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Started on</span><input className="field" type="date" value={f.start} onChange={set('start')} /></label>
        <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Matures on</span><input className="field" type="date" value={f.maturity} onChange={set('maturity')} /></label>
        <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Maturity amount on the receipt (₹, optional)</span><input className="field num" inputMode="decimal" value={f.stated} onChange={set('stated')} placeholder="Makes the estimate exact" /></label>
        <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">Whose is it?</span>
          <select className="field" value={member} onChange={set('member')}>{members.data?.map((m) => <option key={m.id} value={m.id}>{m.display_name}</option>)}</select></label>
        <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">Counts towards</span>
          <select className="field" value={f.goal} onChange={set('goal')}><option value="">No goal yet (General)</option>{goals.data?.items.filter((g) => g.status === 'ACTIVE').map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select></label>
        {save.isError && <div className="sm:col-span-6"><Alert tone="error">{problemMessage(save.error)}</Alert></div>}
        <div className="flex gap-2 sm:col-span-6"><Button type="submit" disabled={!valid} loading={save.isPending}>{fd ? 'Save changes' : 'Add deposit'}</Button><Button type="button" variant="ghost" onClick={onDone}>Cancel</Button></div>
      </form>
    </Card>
  )
}

function CloseForm({ fd, onDone }: { fd: FixedDeposit; onDone: () => void }) {
  const qc = useQueryClient()
  const [on, setOn] = useState('')
  const [amt, setAmt] = useState('')
  const save = useMutation({
    mutationFn: () => closeFD(fd.id, { closed_on: on || null, closed_amount: amt || null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['fds'] }); qc.invalidateQueries({ queryKey: ['goals'] }); qc.invalidateQueries({ queryKey: ['projections'] }); onDone() },
  })
  return (
    <Card className="mb-5">
      <CardHeader title={`Close ${fd.bank} deposit`} hint="Use this when it has matured and been paid out, renewed or broken. The record is kept; the money stops counting here. If you renewed it, add the new deposit separately." />
      <div className="grid gap-4 sm:grid-cols-6">
        <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Closed on (empty = today)</span><input className="field" type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
        <label className="sm:col-span-2"><span className="mb-1 block text-sm font-medium">Amount you received (₹, optional)</span><input className="field num" inputMode="decimal" value={amt} onChange={(e) => setAmt(e.target.value)} /></label>
        {save.isError && <div className="sm:col-span-6"><Alert tone="error">{problemMessage(save.error)}</Alert></div>}
        <div className="flex gap-2 sm:col-span-6"><Button onClick={() => save.mutate()} loading={save.isPending}>Close deposit</Button><Button variant="ghost" onClick={onDone}>Cancel</Button></div>
      </div>
    </Card>
  )
}

export function FixedDeposits() {
  const [showClosed, setShowClosed] = useState(false)
  const [f, setF] = useState<Filters>(NO_FILTER)
  const [mode, setMode] = useState<null | { kind: 'new' } | { kind: 'edit'; fd: FixedDeposit } | { kind: 'close'; fd: FixedDeposit }>(null)
  const q = useQuery({ queryKey: ['fds', showClosed], queryFn: () => getFDs(showClosed) })
  const t = q.data?.totals
  const items = (q.data?.items ?? []).filter((fd) => !f.member || fd.member_id === f.member)
  return (
    <div>
      <PageHeader title="Fixed Deposits" subtitle="Bank FDs you enter by hand or import from your bank's file. They count towards the goal or bucket you pick, as safe, interest-earning money." action={<div className="flex gap-2"><Link to="/imports?tab=fd"><Button icon={<FileUp className="h-4 w-4" />}>Import bank file</Button></Link><Button icon={<Plus className="h-4 w-4" />} onClick={() => setMode({ kind: 'new' })}>Add FD</Button></div>} />
      {mode?.kind === 'new' && <FDForm onDone={() => setMode(null)} />}
      {mode?.kind === 'edit' && <FDForm key={mode.fd.id} fd={mode.fd} onDone={() => setMode(null)} />}
      {mode?.kind === 'close' && <CloseForm key={mode.fd.id} fd={mode.fd} onDone={() => setMode(null)} />}
      {q.isError && <Alert tone="error">{problemMessage(q.error)}</Alert>}
      {t && t.matured_not_closed > 0 && <Alert tone="warning" title="Some deposits have matured">{t.matured_not_closed} deposit(s) are past their maturity date. Once the money is paid out or renewed, close them here so the totals stay right.</Alert>}
      {t && (
        <div className="mb-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Stat label="Deposits" value={t.count} sub={t.maturing_90_days ? `${t.maturing_90_days} maturing within 90 days` : 'none maturing within 90 days'} icon={<Landmark className="h-4 w-4" />} />
          <Stat label="Amount deposited" value={fmtMoney(t.principal)} />
          <Stat label="Worth today (estimate)" value={fmtMoney(t.value_today)} />
          <Stat label="Interest earned so far" value={fmtMoney(t.interest_so_far)} tone="ok" />
        </div>
      )}
      {(q.data?.items.length ?? 0) > 0 && <FilterBar value={f} onChange={setF} platforms={false} />}
      {q.data && q.data.items.length === 0 ? (
        <EmptyState icon={<Landmark className="h-6 w-6" />} title="No fixed deposits yet" action={<Button onClick={() => setMode({ kind: 'new' })}>Add your first FD</Button>}>Add a deposit and choose which goal or bucket it belongs to. It then counts in that goal's value and in its projection.</EmptyState>
      ) : (
        <Card className="overflow-x-auto p-0">
          <table className="w-full text-sm">
            <thead><tr className="border-b border-border text-left text-xs uppercase tracking-wide text-muted"><th className="p-3">Deposit</th><th className="p-3 text-right">Deposited</th><th className="p-3 text-right">Rate</th><th className="p-3 text-right">Worth today</th><th className="p-3 text-right">At maturity</th><th className="p-3">Matures</th><th className="p-3">Counts towards</th><th className="p-3" /></tr></thead>
            <tbody>
              {items.map((fd) => (
                <tr key={fd.id} className="border-b border-border last:border-0">
                  <td className="p-3"><div className="font-medium">{fd.label || fd.bank}</div><div className="text-xs text-muted">{fd.label ? `${fd.bank} · ` : ''}{fd.member}{fd.account_last4 ? ` · a/c ••${fd.account_last4}` : ''}{fd.source === 'IMPORT' && <Badge className="ml-1.5 px-1.5 py-0 text-[10.5px]" tone="info">Imported</Badge>}</div></td>
                  <td className="num p-3 text-right">{fmtMoney(fd.principal)}</td>
                  <td className="num p-3 text-right">{rateToPct(fd.interest_rate)}%<div className="text-xs text-muted">{COMPOUNDING[fd.compounding]}</div></td>
                  <td className="num p-3 text-right font-medium">{fmtMoney(fd.value_today)}<div className="text-xs font-normal text-success">+{fmtMoney(fd.interest_so_far)}</div></td>
                  <td className="num p-3 text-right">{fmtMoney(fd.maturity_value)}{fd.maturity_amount_stated && <div className="text-xs text-muted">from receipt</div>}</td>
                  <td className="p-3">{fmtDate(fd.maturity_date)}<div className="mt-0.5">{fd.state === 'MATURED' ? <Badge tone="warn">Matured</Badge> : fd.state === 'CLOSED' ? <Badge>Closed</Badge> : <span className="text-xs text-muted">in {fd.days_to_maturity} days</span>}</div></td>
                  <td className="p-3">{fd.goal_name ?? <span className="text-muted">General</span>}</td>
                  <td className="p-3 text-right whitespace-nowrap">{fd.status === 'ACTIVE' && (<>
                    <Button size="sm" variant="ghost" icon={<Pencil className="h-4 w-4" />} onClick={() => setMode({ kind: 'edit', fd })}>Edit</Button>
                    <Button size="sm" variant="ghost" icon={<XCircle className="h-4 w-4" />} onClick={() => setMode({ kind: 'close', fd })}>Close</Button></>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      <label className="mt-4 flex items-center gap-2 text-sm text-muted"><input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />Show closed deposits</label>
      <p className="mt-3 text-xs text-muted">Values are estimates that grow day by day at the effective rate and stop at maturity. If you enter the maturity amount printed on the receipt, the estimate follows it exactly. Interest is before tax (TDS).</p>
    </div>
  )
}
