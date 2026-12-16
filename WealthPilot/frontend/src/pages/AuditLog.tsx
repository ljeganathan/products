import { useQuery } from '@tanstack/react-query'
import { ScrollText } from 'lucide-react'
import { Fragment, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { EmptyState, PageHeader } from '@/components/ui/kit'
import { getAudit } from '@/lib/reportsApi'

const PAGE = 50
const when = (iso: string) => new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
const nice = (s: string) => s.replace(/_/g, ' ')
const SECURITY = new Set(['login', 'locked', 'change_password', 'reset_password', 'reset_password_cli', 'setup_owner', 'revoke', 'revoke_others', 'remove', 'grant'])

function Diff({ before, after }: { before: Record<string, unknown> | null; after: Record<string, unknown> | null }) {
  const keys = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])]
  if (!keys.length) return <p className="text-sm text-muted">No details were recorded.</p>
  const show = (v: unknown) => (v == null ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v))
  return (
    <table className="w-full text-sm"><thead><tr className="text-left text-xs text-muted"><th className="pr-4">Field</th><th className="pr-4">Before</th><th>After</th></tr></thead>
      <tbody>{keys.map((k) => <tr key={k}><td className="pr-4 font-medium">{nice(k)}</td><td className="pr-4 break-all text-muted">{show(before?.[k])}</td><td className="break-all">{show(after?.[k])}</td></tr>)}</tbody></table>
  )
}

export function AuditLog() {
  const [kind, setKind] = useState('')
  const [action, setAction] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState('')
  const q = useQuery({
    queryKey: ['audit', kind, action, from, to, page],
    queryFn: () => getAudit({ limit: PAGE, offset: page * PAGE, ...(kind && { entity_type: kind }), ...(action && { action }), ...(from && { date_from: from }), ...(to && { date_to: to }) }),
  })
  const d = q.data
  const reset = (fn: () => void) => { fn(); setPage(0); setOpen('') }
  return (
    <div>
      <PageHeader title="Audit log" subtitle="Who changed what, and when. Entries are added by the app and can never be edited or deleted." />
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <label className="text-sm"><span className="mb-1 block font-medium">What</span><select className="field max-w-44" value={kind} onChange={(e) => reset(() => setKind(e.target.value))}><option value="">Everything</option>{d?.kinds.map((k) => <option key={k} value={k}>{nice(k)}</option>)}</select></label>
        <label className="text-sm"><span className="mb-1 block font-medium">Action</span><select className="field max-w-44" value={action} onChange={(e) => reset(() => setAction(e.target.value))}><option value="">Any</option>{d?.actions.map((k) => <option key={k} value={k}>{nice(k)}</option>)}</select></label>
        <label className="text-sm"><span className="mb-1 block font-medium">From</span><input className="field" type="date" value={from} onChange={(e) => reset(() => setFrom(e.target.value))} /></label>
        <label className="text-sm"><span className="mb-1 block font-medium">To</span><input className="field" type="date" value={to} onChange={(e) => reset(() => setTo(e.target.value))} /></label>
      </div>
      <Card className="overflow-x-auto p-0">
        {d && d.items.length === 0 ? <EmptyState icon={<ScrollText className="size-6" />} title="Nothing matches">Try a wider date range or another filter.</EmptyState> : (
          <table className="tbl">
            <thead><tr><th>When</th><th>Who</th><th>What</th><th>Action</th><th /></tr></thead>
            <tbody>{d?.items.map((e) => (
              <Fragment key={e.id}>
                <tr>
                  <td className="whitespace-nowrap">{when(e.at)}</td><td>{e.user ?? <span className="text-muted">System</span>}</td>
                  <td>{nice(e.entity_type)}{e.note ? <div className="text-xs text-muted">{e.note}</div> : null}</td>
                  <td><Badge tone={SECURITY.has(e.action) ? 'info' : 'neutral'}>{nice(e.action)}</Badge></td>
                  <td className="r">{(e.before || e.after) && <button className="text-sm font-semibold text-primary hover:underline" onClick={() => setOpen(open === e.id ? '' : e.id)}>{open === e.id ? 'Hide' : 'Details'}</button>}</td>
                </tr>
                {open === e.id && <tr><td colSpan={5} className="bg-slate-50"><Diff before={e.before} after={e.after} />{e.ip && <p className="mt-2 text-xs text-muted">From address {e.ip}</p>}</td></tr>}
              </Fragment>
            ))}</tbody>
          </table>
        )}
      </Card>
      {d && d.total > PAGE && (
        <div className="mt-4 flex items-center justify-between text-sm">
          <span className="text-muted">{page * PAGE + 1}–{Math.min((page + 1) * PAGE, d.total)} of {d.total}</span>
          <div className="flex gap-2"><Button size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Newer</Button><Button size="sm" disabled={(page + 1) * PAGE >= d.total} onClick={() => setPage(page + 1)}>Older</Button></div>
        </div>
      )}
    </div>
  )
}
