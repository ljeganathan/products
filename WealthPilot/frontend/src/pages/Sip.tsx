import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarClock, Pause, Play, RefreshCw, Square } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { useMe } from '@/app/useMe'
import { fmtDate, fmtMoney } from '@/lib/format'
import { problemMessage } from '@/lib/importsApi'
import { getSips, getUpcoming, refreshSips, updateSip, type Sip } from '@/lib/sipApi'

const STATE: Record<Sip['state'], { tone: 'ok' | 'warn' | 'bad' | 'info' | 'neutral'; text: string }> = {
  ON_TRACK: { tone: 'ok', text: 'On track' }, MISSED: { tone: 'warn', text: 'Missed instalment' }, PAUSED: { tone: 'info', text: 'Paused' },
  ENDED: { tone: 'neutral', text: 'Ended' }, COMPLETED: { tone: 'neutral', text: 'Completed' },
}
const monthName = (ym: string) => { const [y, m] = ym.split('-'); return `${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][Number(m) - 1]} ${y}` }

export function SipPage() {
  const me = useMe()
  const qc = useQueryClient()
  const [showEnded, setShowEnded] = useState(false)
  const list = useQuery({ queryKey: ['sips'], queryFn: getSips })
  const upcoming = useQuery({ queryKey: ['sips-upcoming'], queryFn: () => getUpcoming(45) })
  const done = () => { qc.invalidateQueries({ queryKey: ['sips'] }); qc.invalidateQueries({ queryKey: ['sips-upcoming'] }) }
  const refresh = useMutation({ mutationFn: refreshSips, onSuccess: done })
  const change = useMutation({ mutationFn: (v: { id: string; body: Record<string, unknown> }) => updateSip(v.id, v.body), onSuccess: done })
  const tried = useRef(false)
  // First visit with nothing found yet: look once at the instalment history (shown in the banner below, never silent).
  useEffect(() => {
    if (list.data && list.data.items.length === 0 && me.can_write && !tried.current) { tried.current = true; refresh.mutate() }
  }, [list.data, me.can_write, refresh])
  const t = list.data?.totals
  const items = (list.data?.items ?? []).filter((i) => showEnded || !['ENDED', 'COMPLETED'].includes(i.state))
  return (
    <div className="space-y-6">
      <PageHeader title="SIP Management" subtitle="Your monthly investments, worked out from the instalments on your statements, and what is due next."
        action={me.can_write ? <Button icon={<RefreshCw className="size-4" />} loading={refresh.isPending} onClick={() => refresh.mutate()}>Refresh from my instalments</Button> : undefined} />
      {refresh.data && <Alert tone="success">Found {refresh.data.created} new and updated {refresh.data.updated} SIP{refresh.data.updated === 1 ? '' : 's'}.{refresh.data.left_alone_because_edited ? ` ${refresh.data.left_alone_because_edited} you edited were left as they are.` : ''}{refresh.data.too_few_instalments ? ` ${refresh.data.too_few_instalments} fund(s) have too few instalments to call a SIP.` : ''}</Alert>}
      {(list.error || refresh.error || change.error) && <Alert tone="error">{problemMessage(list.error || refresh.error || change.error)}</Alert>}
      {t && t.with_missed > 0 && <Alert tone="warning" title={`${t.with_missed} SIP${t.with_missed > 1 ? 's' : ''} missed an instalment`}>Check the bank mandate or balance on the date it was due. A month is only flagged a week after its due date.</Alert>}
      {t && t.may_have_stopped > 0 && <Alert tone="info" title="Some SIPs may have stopped">No instalment for over 75 days. If one has really stopped, press End so it leaves your monthly total.</Alert>}

      {list.data && list.data.items.length === 0 ? (
        <Card><EmptyState icon={<CalendarClock className="size-6" />} title="No SIPs found yet" action={me.can_write ? <Button variant="primary" loading={refresh.isPending} onClick={() => refresh.mutate()}>Look for SIPs in my statements</Button> : undefined}>
          WealthPilot looks for funds with at least three monthly instalments in your imported statements.</EmptyState></Card>
      ) : (<>
        {t && (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Monthly SIP total" value={fmtMoney(t.monthly_outflow)} sub={`${t.active} active SIPs`} icon={<CalendarClock className="size-4" />} />
            <Stat label="Due in the next 45 days" value={fmtMoney(upcoming.data?.total)} sub={`${upcoming.data?.items.length ?? 0} instalments`} />
            {t.by_member.slice(0, 2).map((m) => <Stat key={m.member} label={`${m.member} each month`} value={fmtMoney(m.monthly)} />)}
          </div>
        )}
        <div className="grid gap-6 lg:grid-cols-3">
          <Card className="lg:col-span-1">
            <CardHeader title="Coming up" hint="Next 45 days. Weekend dates may shift by a day." />
            {upcoming.data?.items.length ? (
              <ul className="divide-y divide-border">{upcoming.data.items.slice(0, 14).map((u, i) => (
                <li key={u.sip_id + i} className="flex items-center justify-between gap-3 py-2 text-sm"><span className="min-w-0"><span className="block truncate font-medium" title={u.scheme}>{u.scheme}</span><span className="text-xs text-muted">{fmtDate(u.date)} · {u.member}</span></span><span className="num font-medium">{fmtMoney(u.amount)}</span></li>
              ))}</ul>
            ) : <p className="py-6 text-center text-sm text-muted">Nothing due.</p>}
          </Card>
          <Card className="overflow-x-auto p-0 lg:col-span-2">
            <div className="p-5 pb-2"><CardHeader title="Your SIPs" /></div>
            <table className="tbl">
              <thead><tr><th>Fund</th><th className="r">Amount</th><th>Progress</th><th>Next due</th><th /></tr></thead>
              <tbody>{items.map((s) => (
                <tr key={s.id}>
                  <td className="max-w-64"><div className="truncate font-medium" title={s.scheme}>{s.scheme}</div><div className="text-xs text-muted">{s.member} · day {s.day_of_month}{s.origin === 'MANUAL' ? ' · added by you' : s.edited ? ' · edited' : ''}</div>
                    {s.goes_to.length > 0 && <div className="text-xs text-muted">New units go to {s.goes_to.map((g) => `${g.name} ${g.percent}%`).join(', ')}</div>}</td>
                  <td className="r num">{fmtMoney(s.amount)}</td>
                  <td><Badge tone={STATE[s.state].tone}>{STATE[s.state].text}</Badge>
                    <div className="mt-0.5 text-xs text-muted">{s.instalments_paid}{s.instalments_total ? ` of ${s.instalments_total}` : ''} paid{s.last_instalment ? ` · last ${fmtDate(s.last_instalment)}` : ''}</div>
                    {s.missed_months.length > 0 && <div className="text-xs text-warning">Missed: {s.missed_months.slice(-3).map(monthName).join(', ')}{s.missed_months.length > 3 ? ` and ${s.missed_months.length - 3} more` : ''}</div>}</td>
                  <td>{s.next_due ? <>{fmtDate(s.next_due)}<div className="text-xs text-muted">in {s.days_to_next} days</div></> : '—'}</td>
                  <td className="r whitespace-nowrap">{me.can_write && (s.status === 'ACTIVE'
                    ? <><Button size="sm" variant="ghost" icon={<Pause className="size-4" />} onClick={() => change.mutate({ id: s.id, body: { status: 'PAUSED' } })}>Pause</Button><Button size="sm" variant="ghost" icon={<Square className="size-4" />} onClick={() => change.mutate({ id: s.id, body: { status: 'ENDED' } })}>End</Button></>
                    : s.status === 'PAUSED' || s.status === 'ENDED' ? <Button size="sm" variant="ghost" icon={<Play className="size-4" />} onClick={() => change.mutate({ id: s.id, body: { status: 'ACTIVE' } })}>Resume</Button> : null)}</td>
                </tr>
              ))}</tbody>
            </table>
          </Card>
        </div>
        <label className="flex items-center gap-2 text-sm text-muted"><input type="checkbox" checked={showEnded} onChange={(e) => setShowEnded(e.target.checked)} />Show ended and completed SIPs</label>
      </>)}
      <p className="text-xs text-muted">A statement only shows instalments that already happened, so each SIP here is worked out from them and may differ from your bank mandate. Amounts are shown to the whole rupee because statements subtract a small stamp duty. Edit, pause or end any of them; your changes are kept when you refresh.</p>
    </div>
  )
}
