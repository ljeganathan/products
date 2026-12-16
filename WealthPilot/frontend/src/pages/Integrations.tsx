import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, DatabaseZap, RefreshCw, XCircle } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, PageHeader } from '@/components/ui/kit'
import { fetchLiveness, fetchReadiness } from '@/lib/api'
import { fmtDate } from '@/lib/format'
import { problemMessage } from '@/lib/importsApi'
import { getMasterStatus, getNavJobs, getNavStatus, refreshMaster, startNavUpdate } from '@/lib/portfolioApi'

export function Integrations() {
  const qc = useQueryClient()
  const nav = useQuery({ queryKey: ['nav-status'], queryFn: getNavStatus, refetchInterval: (q) => (q.state.data?.last_job?.status === 'RUNNING' ? 2000 : false) })
  const jobs = useQuery({ queryKey: ['nav-jobs'], queryFn: getNavJobs, refetchInterval: nav.data?.last_job?.status === 'RUNNING' ? 4000 : false })
  const master = useQuery({ queryKey: ['master'], queryFn: getMasterStatus })
  const live = useQuery({ queryKey: ['live'], queryFn: fetchLiveness, refetchInterval: 15000, retry: false })
  const ready = useQuery({ queryKey: ['ready'], queryFn: fetchReadiness, refetchInterval: 15000, retry: false })
  const done = () => { qc.invalidateQueries() }
  const update = useMutation({ mutationFn: startNavUpdate, onSuccess: done })
  const mrefresh = useMutation({ mutationFn: refreshMaster, onSuccess: done })
  const n = nav.data
  const job = n?.last_job
  const running = job?.status === 'RUNNING'
  const pct = job?.progress?.total ? Math.round(((job.progress.done ?? 0) / job.progress.total) * 100) : 0
  const needsHistory = n && n.held_schemes > 0 && n.schemes_with_history < n.held_schemes

  return (
    <div className="max-w-4xl space-y-6">
      <PageHeader title="Integrations" subtitle="Where WealthPilot gets prices. We only use AMFI's official public data, and only ask for the funds you hold." />

      <Card>
        <CardHeader title="AMFI NAV data" hint="Daily prices (NAV) for every fund you hold, used to value your portfolio."
          action={<div className="flex gap-2">
            <Button icon={<RefreshCw className="size-4" />} disabled={running || !n?.held_schemes} onClick={() => update.mutate({ kind: 'DAILY' })}>Update today's NAVs</Button>
            <Button variant={needsHistory ? 'primary' : 'secondary'} icon={<DatabaseZap className="size-4" />} disabled={running || !n?.held_schemes} onClick={() => update.mutate({ kind: 'BACKFILL' })}>{needsHistory ? 'Load NAV history' : 'Re-check history'}</Button>
            <Button icon={<DatabaseZap className="size-4" />} disabled={running || !n?.held_schemes} onClick={() => update.mutate({ kind: 'BACKFILL', deep: true })}>Load 5-year history</Button>
          </div>} />
        {update.isError && <Alert tone="error" className="mb-4">{problemMessage(update.error)}</Alert>}
        {!n?.held_schemes && <Alert tone="info" title="Nothing to price yet">Import a statement first. NAVs are fetched only for the funds you hold.</Alert>}
        {n && n.held_schemes > 0 && (
          <dl className="grid gap-4 sm:grid-cols-4">
            <div><dt className="text-xs font-semibold uppercase text-muted">Funds covered</dt><dd className="num mt-1 text-xl font-bold">{n.schemes_with_history} / {n.held_schemes}</dd></div>
            <div><dt className="text-xs font-semibold uppercase text-muted">History from</dt><dd className="mt-1 text-xl font-bold">{fmtDate(n.history_from)}</dd></div>
            <div><dt className="text-xs font-semibold uppercase text-muted">Latest NAV</dt><dd className="mt-1 text-xl font-bold">{fmtDate(n.latest_nav_date)}</dd></div>
            <div><dt className="text-xs font-semibold uppercase text-muted">Status</dt><dd className="mt-1">{running ? <Badge tone="info">Running</Badge> : job?.status === 'FAILED' ? <Badge tone="bad">Failed</Badge> : needsHistory ? <Badge tone="warn">History missing</Badge> : <Badge tone="ok">Up to date</Badge>}</dd></div>
          </dl>
        )}
        {running && (
          <div className="mt-5">
            <div className="mb-1 flex justify-between text-sm"><span className="font-medium">{job?.progress?.message}</span><span className="num text-muted">{pct}%</span></div>
            <div className="h-2.5 overflow-hidden rounded-full bg-slate-200"><div className="h-full rounded-full bg-primary transition-all" style={{ width: `${pct}%` }} /></div>
            <p className="mt-2 text-xs text-muted">This can take a few minutes the first time. You can leave this page; it keeps running.</p>
          </div>
        )}
        {job?.status === 'FAILED' && <Alert tone="error" className="mt-4" title="The last update failed">{job.error}</Alert>}
        {job?.status === 'SUCCEEDED' && <p className="mt-4 flex items-center gap-2 text-sm text-success"><CheckCircle2 className="size-4" />Last update added {job.rows_inserted.toLocaleString()} NAVs{job.rows_corrected ? `, corrected ${job.rows_corrected}` : ''}.</p>}
      </Card>

      <Card>
        <CardHeader title="AMFI scheme list" hint="The master list of every mutual fund, used to recognise your funds on import."
          action={<Button icon={<RefreshCw className="size-4" />} loading={mrefresh.isPending} onClick={() => mrefresh.mutate()}>Refresh list</Button>} />
        <p className="text-sm">{master.data ? <><b className="num">{master.data.schemes.toLocaleString()}</b> schemes loaded.</> : '…'}</p>
        {mrefresh.isError && <Alert tone="error" className="mt-3">{problemMessage(mrefresh.error)}</Alert>}
      </Card>

      <Card>
        <CardHeader title="System" />
        <ul className="space-y-2 text-sm">
          <li className="flex items-center gap-2">{live.isSuccess ? <CheckCircle2 className="size-4 text-success" /> : <XCircle className="size-4 text-danger" />}Backend API {live.isSuccess ? 'is running' : 'is not reachable'}</li>
          <li className="flex items-center gap-2">{ready.data?.status === 'ready' ? <CheckCircle2 className="size-4 text-success" /> : <XCircle className="size-4 text-danger" />}Database {ready.data?.status === 'ready' ? 'is connected' : 'is not ready'}</li>
        </ul>
      </Card>

      <Card className="p-0">
        <div className="p-5 pb-2"><CardHeader title="Recent updates" /></div>
        <table className="tbl">
          <thead><tr><th>Started</th><th>Type</th><th>Result</th><th className="r">New NAVs</th></tr></thead>
          <tbody>{jobs.data?.map((j) => (
            <tr key={j.id}><td className="whitespace-nowrap">{new Date(j.started_at).toLocaleString()}</td><td>{j.kind === 'BACKFILL' ? 'History' : 'Daily'}</td>
              <td><Badge tone={j.status === 'SUCCEEDED' ? 'ok' : j.status === 'FAILED' ? 'bad' : 'info'}>{j.status.toLowerCase()}</Badge>{j.error && <span className="ml-2 text-xs text-danger">{j.error.slice(0, 80)}</span>}</td>
              <td className="r num">{j.rows_inserted.toLocaleString()}</td></tr>
          ))}{jobs.data?.length === 0 && <tr><td colSpan={4} className="py-5 text-center text-muted">No updates yet.</td></tr>}</tbody>
        </table>
      </Card>
    </div>
  )
}
