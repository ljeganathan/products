import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, CheckCircle2, ChevronDown, FileSpreadsheet, History, Undo2, UploadCloud } from 'lucide-react'
import { useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { FdImport } from '@/components/FdImport'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader, Stat, Stepper } from '@/components/ui/kit'
import { fmtDate, fmtMoney, fmtUnits } from '@/lib/format'
import {
  type Batch, TXN_TYPES, confirmBatch, getBatch, getHistory, getReconciliation, getRows, problemMessage, resolve, rollbackBatch, uploadCas,
} from '@/lib/importsApi'
import { cn } from '@/lib/utils'

type Tone = 'ok' | 'bad' | 'warn' | 'neutral'
const tone = (s: string): Tone => (s === 'CONFIRMED' || s === 'NEW' ? 'ok' : s === 'ERROR' ? 'bad' : ['ROLLED_BACK', 'NEEDS_RESOLUTION', 'SOFT_DUPLICATE', 'PREVIEWED'].includes(s) ? 'warn' : 'neutral')
const STATUS_LABEL: Record<string, string> = { PREVIEWED: 'Needs review', CONFIRMED: 'Imported', ROLLED_BACK: 'Rolled back', NEW: 'New', DUPLICATE: 'Duplicate', NEEDS_RESOLUTION: 'Needs decision', NON_FINANCIAL: 'Admin row', SOFT_DUPLICATE: 'Possible duplicate', ERROR: 'Error', SKIPPED_BY_USER: 'Skipped' }
const label = (s: string) => STATUS_LABEL[s] ?? s

export function Imports() {
  const qc = useQueryClient()
  const [batchId, setBatchId] = useState<string | null>(null)
  const [params, setParams] = useSearchParams()
  const kind = params.get('tab') === 'fd' ? 'fd' : 'mf'
  const [error, setError] = useState<string | null>(null)
  const history = useQuery({ queryKey: ['imports', 'history'], queryFn: getHistory })
  const batch = useQuery({ queryKey: ['imports', batchId], queryFn: () => getBatch(batchId!), enabled: !!batchId })
  const refresh = () => qc.invalidateQueries()
  const onErr = (e: unknown) => setError(problemMessage(e))
  const upload = useMutation({ mutationFn: uploadCas, onSuccess: (b) => { setError(null); setBatchId(b.batch_id); refresh() }, onError: onErr })

  if (batchId && batch.data) {
    return (
      <div className="pb-24">
        <button className="mb-4 inline-flex items-center gap-1.5 text-sm font-semibold text-primary hover:underline" onClick={() => { setBatchId(null); setError(null) }}>
          <ArrowLeft className="size-4" /> All imports
        </button>
        {error && <Alert tone="error" className="mb-4" title="That did not work">{error}</Alert>}
        <BatchPanel b={batch.data} onChange={refresh} onError={onErr} />
      </div>
    )
  }

  return (
    <div>
      <PageHeader title="Data Imports" subtitle={kind === 'fd' ? "Bring in your bank's fixed deposit summary. You see every row and choose what happens before anything is saved." : 'Bring in your mutual fund statements. Nothing touches your portfolio until you review it and press Confirm.'} />
      <div className="mb-5 inline-flex gap-1 rounded-xl bg-slate-100 p-1" role="tablist">
        {([['mf', 'Mutual fund statement'], ['fd', 'Fixed deposits (bank file)']] as const).map(([k, text]) => (
          <button key={k} role="tab" aria-selected={kind === k} onClick={() => setParams(k === 'fd' ? { tab: 'fd' } : {})}
            className={`rounded-lg px-4 py-1.5 text-sm font-medium transition ${kind === k ? 'bg-white text-foreground shadow-sm' : 'text-muted hover:text-foreground'}`}>{text}</button>
        ))}
      </div>
      {kind === 'fd' ? <FdImport /> : <>
      {error && <Alert tone="error" className="mb-4" title="Upload failed">{error}</Alert>}
      <DropZone busy={upload.isPending} onFile={(f) => upload.mutate(f)} />
      <Card className="mt-6 p-0">
        <div className="p-5 pb-0"><CardHeader title="Import history" hint="Every file you have uploaded, including rolled-back ones." /></div>
        {history.data?.length === 0 ? (
          <EmptyState icon={<History className="size-6" />} title="No imports yet">Your uploaded statements will be listed here.</EmptyState>
        ) : (
          <table className="tbl">
            <thead><tr><th>Uploaded</th><th>File</th><th>PAN</th><th className="r">Rows</th><th>Status</th><th /></tr></thead>
            <tbody>
              {history.data?.map((h) => (
                <tr key={h.batch_id}>
                  <td className="whitespace-nowrap">{fmtDate(h.uploaded_at)}</td><td className="max-w-64 truncate font-medium">{h.file_name}</td>
                  <td>{h.pan_masked}</td><td className="r num">{h.counts?.rows ?? '—'}</td>
                  <td><Badge tone={tone(h.status)}>{label(h.status)}</Badge></td>
                  <td className="r"><Button size="sm" onClick={() => { setBatchId(h.batch_id); setError(null) }}>Open</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      </>}
    </div>
  )
}

function DropZone({ onFile, busy }: { onFile: (f: File) => void; busy: boolean }) {
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  return (
    <div
      onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) onFile(f) }}
      className={cn('flex flex-col items-center rounded-2xl border-2 border-dashed bg-card px-6 py-12 text-center transition-colors', over ? 'border-primary bg-primary-soft' : 'border-border-strong')}
    >
      <div className="mb-3 grid size-14 place-items-center rounded-full bg-primary-soft text-primary"><UploadCloud className="size-7" /></div>
      <div className="text-lg font-semibold">{busy ? 'Reading and validating your file…' : 'Drop your MF Central statement here'}</div>
      <p className="mt-1 max-w-lg text-sm text-muted">Detailed CAS in Excel format (.xlsx), one file per PAN. Your PAN and folio numbers are encrypted and only shown masked.</p>
      <Button variant="primary" className="mt-5" loading={busy} icon={<FileSpreadsheet className="size-4" />} onClick={() => input.current?.click()}>Choose Excel file</Button>
      <input ref={input} type="file" accept=".xlsx" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = '' }} />
    </div>
  )
}

function remaining(b: Batch) {
  const t = b.tasks
  return (t.member.needed ? 1 : 0) + t.schemes.length + t.txn_types.length + t.folios.length + t.soft_duplicates.length
}

function BatchPanel({ b, onChange, onError }: { b: Batch; onChange: () => void; onError: (e: unknown) => void }) {
  const [accept, setAccept] = useState(false)
  const [reason, setReason] = useState('')
  const [showRows, setShowRows] = useState(false)
  const done = b.status === 'CONFIRMED' || b.status === 'ROLLED_BACK'
  const left = remaining(b)
  const step = done ? 3 : left > 0 || b.counts.ERROR ? 1 : 2
  const confirm = useMutation({ mutationFn: () => confirmBatch(b.batch_id, accept), onSuccess: onChange, onError })
  const rollback = useMutation({ mutationFn: () => rollbackBatch(b.batch_id, reason), onSuccess: () => { setReason(''); onChange() }, onError })
  const c = b.counts

  return (
    <div className="space-y-5">
      <div>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold tracking-tight">{b.file_name}</h1>
          <Badge tone={tone(b.status)}>{label(b.status)}</Badge>
        </div>
        <p className="mt-1 text-sm text-muted">PAN {b.pan_masked} · {b.header_name ?? 'unnamed'} · statement period {fmtDate(b.period.from)} to {fmtDate(b.period.to)}</p>
      </div>

      <Card className="py-4"><Stepper steps={['Upload', 'Resolve decisions', 'Review', 'Done']} current={step} /></Card>

      {b.identical_file_batches?.length > 0 && <Alert tone="warning" title="This exact file was imported before">Duplicate rows are skipped automatically, so nothing will be double counted.</Alert>}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Rows read" value={c.rows} sub={`${c.financial} transactions + ${c.non_financial} admin rows`} />
        <Stat label="New to import" value={c.NEW ?? 0} tone="ok" sub={`${c.DUPLICATE ?? 0} already in your ledger`} />
        <Stat label="Need attention" value={(c.NEEDS_RESOLUTION ?? 0) + (c.SOFT_DUPLICATE ?? 0) + (c.ERROR ?? 0)} tone={(c.NEEDS_RESOLUTION ?? 0) + (c.SOFT_DUPLICATE ?? 0) + (c.ERROR ?? 0) ? 'warn' : undefined} sub="Decisions or errors" />
        <Stat label="Units match statement" value={`${b.holdings.units_ok} / ${b.holdings.rows}`} tone={b.holdings.units_mismatch ? 'bad' : 'ok'} sub={`${b.switch_pairs.paired} switch pairs · ${b.holdings.exited} exited funds`} />
      </div>

      <Card>
        <CardHeader title="Cross-checks" hint="We compare the file's own totals with the sum of its rows." />
        <div className="flex flex-wrap gap-2">
          {Object.entries(b.control_totals).map(([k, v]) => (
            <Badge key={k} tone={v.ok ? 'ok' : v.ok === false ? 'bad' : 'neutral'}>{v.ok ? <CheckCircle2 className="size-3.5" /> : null}{k.replace('_', ' ')} {v.ok ? 'matches' : v.ok === false ? 'differs' : 'n/a'}</Badge>
          ))}
        </div>
      </Card>

      {!done && <Tasks b={b} onChange={onChange} onError={onError} />}

      {b.status === 'CONFIRMED' && (
        <Card>
          <CardHeader title="Imported" hint="This import is in your ledger. You can undo it; transactions are voided, never deleted, so history stays auditable." />
          <div className="flex flex-wrap items-center gap-2">
            <input className="field max-w-sm" placeholder="Reason for rolling back (required)" value={reason} onChange={(e) => setReason(e.target.value)} />
            <Button variant="danger" icon={<Undo2 className="size-4" />} disabled={reason.trim().length < 3} loading={rollback.isPending} onClick={() => rollback.mutate()}>Roll back this import</Button>
          </div>
          <Recon id={b.batch_id} />
        </Card>
      )}
      {b.status === 'ROLLED_BACK' && <Alert tone="warning" title="Rolled back">{b.rollback_reason}</Alert>}

      <Card className="p-0">
        <details>
          <summary className="flex cursor-pointer list-none items-center justify-between p-5 text-base font-semibold">Holdings check: units from transactions vs your statement <ChevronDown className="size-4 text-muted" /></summary>
          <table className="tbl">
            <thead><tr><th>Scheme</th><th>Folio</th><th className="r">Statement units</th><th className="r">From transactions</th><th /></tr></thead>
            <tbody>{b.holding_preview.map((h) => (
              <tr key={h.row_id}><td className="max-w-96 truncate">{h.scheme_name}</td><td>{h.folio_masked}</td>
                <td className="r num">{fmtUnits(h.cas_units)}</td><td className="r num">{fmtUnits(h.derived_units)}</td>
                <td><Badge tone={h.ok ? 'ok' : 'warn'}>{h.ok ? 'Match' : `Differs ${fmtUnits(h.diff)}`}</Badge></td></tr>
            ))}</tbody>
          </table>
        </details>
      </Card>

      <Card className="p-0">
        <div className="flex items-center justify-between p-5">
          <CardHeader title="Every source row" hint="Nothing is hidden or dropped. See how each line of your file was treated." />
          <Button size="sm" onClick={() => setShowRows((s) => !s)}>{showRows ? 'Hide rows' : 'Show rows'}</Button>
        </div>
        {showRows && <Rows id={b.batch_id} />}
      </Card>

      {!done && (
        <div className="fixed inset-x-0 bottom-0 z-10 border-t border-border bg-white/95 px-10 py-3 shadow-[0_-4px_12px_rgb(15_23_42/0.06)] backdrop-blur" style={{ left: '16rem' }}>
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3">
            <div className="text-sm">
              {left > 0 ? <span className="font-semibold text-warning">{left} decision{left > 1 ? 's' : ''} left before you can import</span>
                : b.blocking.length ? <span className="font-semibold text-warning">{b.blocking[0]}</span>
                : <span className="font-semibold text-success">Everything checks out. Ready to import {c.NEW ?? 0} new transactions.</span>}
              {b.reconciliation_mismatch && (
                <label className="mt-1 flex items-center gap-2 text-[13px] text-warning"><input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} />Units or totals differ from the statement. I reviewed this and want to continue.</label>
              )}
            </div>
            <Button variant="primary" disabled={!b.can_confirm || (b.reconciliation_mismatch && !accept)} loading={confirm.isPending} onClick={() => confirm.mutate()}>Confirm import</Button>
          </div>
        </div>
      )}
    </div>
  )
}

function Tasks({ b, onChange, onError }: { b: Batch; onChange: () => void; onError: (e: unknown) => void }) {
  const t = b.tasks
  const send = useMutation({ mutationFn: (items: Record<string, unknown>[]) => resolve(b.batch_id, items), onSuccess: onChange, onError })
  const [name, setName] = useState(t.member.header_name ?? '')
  const [pick, setPick] = useState<Record<string, string>>({})
  const [types, setTypes] = useState<Record<string, string>>({})
  if (remaining(b) === 0) return <Alert tone="success" title="Nothing needs your decision">All members, funds and transaction types were recognised.</Alert>

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-lg font-bold">Decisions needed ({remaining(b)})</h2>
        <p className="text-sm text-muted">We never guess when it could mix up plans or people. Each choice is remembered for future imports.</p>
      </div>

      {t.member.needed && (
        <Card>
          <CardHeader title={`Whose PAN is ${t.member.pan_masked}?`} hint={t.member.header_name ? `The statement is addressed to “${t.member.header_name}”.` : undefined} />
          <div className="flex flex-wrap items-center gap-3">
            {t.member.family_members.length > 0 && (
              <select className="field max-w-xs" defaultValue="" onChange={(e) => e.target.value && send.mutate([{ kind: 'MAP_MEMBER', member_id: e.target.value }])}>
                <option value="">Pick an existing member…</option>
                {t.member.family_members.map((m) => <option key={m.id} value={m.id}>{m.display_name}{m.pan_last4 ? ` (PAN …${m.pan_last4})` : ''}</option>)}
              </select>
            )}
            {t.member.family_members.length > 0 && <span className="text-sm text-muted">or</span>}
            <input className="field max-w-xs" value={name} onChange={(e) => setName(e.target.value)} placeholder="Name of new member" />
            <Button variant="primary" disabled={!name.trim()} loading={send.isPending} onClick={() => send.mutate([{ kind: 'MAP_MEMBER', create_display_name: name }])}>Create member</Button>
          </div>
        </Card>
      )}

      {t.schemes.map((s) => {
        const sel = pick[s.scheme_key] ?? s.suggested_scheme_id ?? s.candidates[0]?.scheme_id ?? ''
        return (
          <Card key={s.scheme_key}>
            <div className="mb-1 flex flex-wrap items-center gap-2"><h3 className="text-base font-semibold">{s.raw_name}</h3><Badge>{s.rows} transactions</Badge></div>
            <p className="mb-3 text-[13px] text-muted">{s.reason}.{s.cas_implied_nav ? ` The NAV implied by your statement is ${s.cas_implied_nav}. The closest AMFI match is suggested.` : ''}</p>
            {s.candidates.length === 0 ? <Alert tone="error">No candidate found in the AMFI list. Refresh the scheme master under Integrations.</Alert> : (
              <div className="space-y-2">
                {s.candidates.map((c) => {
                  const on = sel === c.scheme_id
                  const best = s.suggested_scheme_id === c.scheme_id
                  return (
                    <label key={c.scheme_id} className={cn('flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition-colors', on ? 'border-primary bg-primary-soft' : 'border-border hover:border-border-strong hover:bg-slate-50')}>
                      <input type="radio" className="mt-1 accent-[var(--primary)]" name={s.scheme_key} checked={on} onChange={() => setPick({ ...pick, [s.scheme_key]: c.scheme_id })} />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{c.display_name}</span>
                          {best && <Badge tone="info">Suggested</Badge>}
                          {c.nav_gap_pct != null && <Badge tone={c.nav_gap_pct <= 3 ? 'ok' : 'warn'}>NAV gap {c.nav_gap_pct}%</Badge>}
                        </div>
                        <div className="mt-0.5 text-xs text-muted">{c.plan} · {c.option} · AMFI code {c.amfi_code} · {c.isin ?? 'no ISIN'} · latest NAV {c.latest_nav ?? '—'}</div>
                      </div>
                    </label>
                  )
                })}
                <div className="pt-1"><Button variant="primary" disabled={!sel} loading={send.isPending}
                  onClick={() => send.mutate([{ kind: 'MAP_SCHEME', scheme_key: s.scheme_key, raw_name: s.raw_name, scheme_id: sel, save_alias: true }])}>Use selected scheme</Button></div>
              </div>
            )}
          </Card>
        )
      })}

      {t.txn_types.map((x) => (
        <Card key={x.desc_key}>
          <CardHeader title="Unrecognised transaction type" hint={`“${x.example}” appears in ${x.rows} rows. What kind of transaction is it?`} />
          <div className="flex flex-wrap items-center gap-3">
            <select className="field max-w-xs" value={types[x.desc_key] ?? ''} onChange={(e) => setTypes({ ...types, [x.desc_key]: e.target.value })}>
              <option value="">Choose type…</option>{TXN_TYPES.map((tt) => <option key={tt}>{tt}</option>)}
            </select>
            <Button variant="primary" disabled={!types[x.desc_key]} onClick={() => send.mutate([{ kind: 'MAP_TXN_TYPE', desc_key: x.desc_key, txn_type: types[x.desc_key] }])}>Apply</Button>
          </div>
        </Card>
      ))}

      {t.folios.map((f) => (
        <Card key={f.scheme_key}>
          <CardHeader title="Which folio?" hint={`“${f.scheme_key}” appears in several folios. Pick the folio its transactions belong to.`} />
          <div className="flex flex-wrap gap-2">{f.candidates.map((c) => <Button key={c.folio_hash} onClick={() => send.mutate([{ kind: 'CHOOSE_FOLIO', scheme_key: f.scheme_key, folio_hash: c.folio_hash }])}>{c.folio_masked}</Button>)}</div>
        </Card>
      ))}

      {t.soft_duplicates.map((d) => (
        <Card key={d.row_id}>
          <CardHeader title="Possible duplicate" hint={`Row ${d.row_number}: ${d.scheme} on ${fmtDate(d.date)}, ${fmtUnits(d.units)} units, ${fmtMoney(d.amount)} looks like an entry you already have.`} />
          <div className="flex gap-2">
            <Button onClick={() => send.mutate([{ kind: 'SOFT_DUP', row_id: d.row_id, decision: 'KEEP' }])}>Keep both</Button>
            <Button onClick={() => send.mutate([{ kind: 'SOFT_DUP', row_id: d.row_id, decision: 'SKIP' }])}>Skip this row</Button>
          </div>
        </Card>
      ))}
    </div>
  )
}

function Rows({ id }: { id: string }) {
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const q = useQuery({ queryKey: ['imports', id, 'rows', status, offset], queryFn: () => getRows(id, status, 'TRANSACTION', offset) })
  return (
    <div className="border-t border-border">
      <div className="flex items-center gap-3 p-4">
        <select className="field max-w-52" value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0) }}>
          <option value="">All statuses</option>
          {Object.keys(STATUS_LABEL).filter((s) => !['PREVIEWED', 'CONFIRMED', 'ROLLED_BACK'].includes(s)).map((s) => <option key={s} value={s}>{label(s)}</option>)}
        </select>
        <span className="text-xs text-muted">{q.data ? `${q.data.total} rows` : ''}</span>
      </div>
      <table className="tbl">
        <thead><tr><th>#</th><th>Date</th><th>Description</th><th className="r">Units</th><th className="r">Amount</th><th>Status</th></tr></thead>
        <tbody>{q.data?.items.map((r) => (
          <tr key={r.id}>
            <td className="num text-muted">{r.row_number}</td><td className="whitespace-nowrap">{r.raw.date}</td>
            <td className="max-w-96"><div className="truncate" title={r.raw.description}>{r.raw.description}</div>{r.issues.map((i) => <div key={i.code} className="text-xs text-warning">{i.message}</div>)}</td>
            <td className="r num">{r.raw.units}</td><td className="r num">{r.raw.amount}</td><td><Badge tone={tone(r.status)}>{label(r.status)}</Badge></td></tr>
        ))}</tbody>
      </table>
      <div className="flex items-center gap-3 border-t border-border p-3 text-xs text-muted">
        <Button size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>Previous</Button>
        <span>{q.data ? `${q.data.total === 0 ? 0 : offset + 1}–${Math.min(offset + 50, q.data.total)} of ${q.data.total}` : ''}</span>
        <Button size="sm" disabled={!q.data || offset + 50 >= q.data.total} onClick={() => setOffset(offset + 50)}>Next</Button>
      </div>
    </div>
  )
}

function Recon({ id }: { id: string }) {
  const q = useQuery({ queryKey: ['imports', id, 'recon'], queryFn: () => getReconciliation(id) })
  const bad = q.data?.items.filter((i) => i.status !== 'OK') ?? []
  return <p className="mt-4 text-sm">Reconciliation: {q.data ? `${q.data.items.length} checks, ` : ''}<Badge tone={bad.length ? 'bad' : 'ok'}>{bad.length ? `${bad.length} need investigation` : 'all OK'}</Badge></p>
}
