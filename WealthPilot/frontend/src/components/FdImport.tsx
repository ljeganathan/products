import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, FileSpreadsheet, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert } from '@/components/ui/kit'
import { fmtDate, fmtMoney } from '@/lib/format'
import { commitFdFile, previewFdFile, type Action, type FdImportPreview, type FdImportResult, type FdImportRow, type RowStatus } from '@/lib/fdImportApi'
import { problemMessage } from '@/lib/importsApi'
import { getMembers } from '@/lib/portfolioApi'

const STATUS: Record<RowStatus, { tone: 'ok' | 'warn' | 'bad' | 'info' | 'neutral'; text: string }> = {
  NEW: { tone: 'ok', text: 'New' }, DUPLICATE: { tone: 'neutral', text: 'Already imported' }, CHANGED: { tone: 'warn', text: 'Figures changed' },
  MATCHES_MANUAL: { tone: 'info', text: 'Matches your entry' }, DUPLICATE_IN_FILE: { tone: 'neutral', text: 'Repeated in file' },
  ALREADY_CLOSED: { tone: 'neutral', text: 'Closed by you' }, INVALID: { tone: 'bad', text: "Can't read" },
}
const ACTION: Record<Action, string> = { ADD: 'Add as new', UPDATE: 'Update with bank figures', LINK: 'Link to my entry', SKIP: 'Skip' }
const money = (v: string | null) => (v == null ? '—' : fmtMoney(v))

export function FdImport() {
  const qc = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [member, setMember] = useState('')
  const [bank, setBank] = useState('')
  const [choice, setChoice] = useState<Record<string, Action>>({})
  const [prev, setPrev] = useState<FdImportPreview | null>(null)
  const [done, setDone] = useState<FdImportResult | null>(null)
  const members = useQuery({ queryKey: ['members'], queryFn: getMembers })

  const read = useMutation({
    mutationFn: (f: File) => previewFdFile(f, bank || undefined, member || undefined),
    onSuccess: (p) => {
      setPrev(p); setBank(p.file.bank); setMember((m) => m || p.suggested_member_id || '')
      setChoice(Object.fromEntries(p.rows.filter((r) => r.key).map((r) => [r.key as string, r.default])))
    },
  })
  const save = useMutation({
    mutationFn: () => commitFdFile(file as File, member, bank, choice),
    onSuccess: (r) => { setDone(r); for (const k of ['fds', 'overview', 'goals', 'projections']) qc.invalidateQueries({ queryKey: [k] }) },
  })

  const picked = (f: File | null) => { setFile(f); setPrev(null); setDone(null); setChoice({}); if (f) read.mutate(f) }
  const apply = prev ? prev.rows.filter((r) => r.key && choice[r.key] && choice[r.key] !== 'SKIP') : []
  const n = (a: Action) => apply.filter((r) => choice[r.key as string] === a).length

  if (done) {
    const c = done.counts
    return (
      <Card className="border-success/40">
        <CardHeader title="Import finished" action={<Button onClick={() => picked(null)}>Import another file</Button>} />
        <p className="flex items-center gap-2 text-sm"><CheckCircle2 className="size-5 text-success" /><span><b>{c.added}</b> added · <b>{c.updated}</b> updated · <b>{c.linked}</b> linked to your own entries · <b>{c.skipped}</b> skipped</span></p>
        <p className="mt-2 text-xs text-muted">Every row of the file is accounted for. Added deposits are under General; give each one a goal with Edit. The account number was not saved, only its last four digits. Each change is in the Audit log.</p>
      </Card>
    )
  }
  return (
    <Card>
      <CardHeader title="Import fixed deposits from a bank file" hint="Upload the FD summary your bank gives you (.xls or .xlsx). Deposits already imported are recognised, so uploading the same file again changes nothing." />
      <div className="grid gap-4 sm:grid-cols-6">
        <div className="sm:col-span-6">
          <input ref={input} type="file" accept=".xls,.xlsx" className="hidden" onChange={(e) => picked(e.target.files?.[0] ?? null)} />
          <button type="button" onClick={() => input.current?.click()} className="flex w-full items-center gap-3 rounded-xl border-2 border-dashed border-border bg-slate-50 px-4 py-5 text-left hover:border-primary">
            {file ? <FileSpreadsheet className="size-6 text-primary" /> : <Upload className="size-6 text-muted" />}
            <span><span className="block text-sm font-semibold">{file ? file.name : 'Choose the bank file'}</span><span className="text-xs text-muted">{file ? 'Choose another file to start again' : 'The file is read here and not kept. Account numbers are never saved.'}</span></span>
          </button>
        </div>
        {read.isError && <div className="sm:col-span-6"><Alert tone="error">{problemMessage(read.error)}</Alert></div>}
        {read.isPending && <p className="text-sm text-muted sm:col-span-6">Reading the file…</p>}
      </div>

      {prev && (
        <div className="mt-5 space-y-4">
          <div className="grid gap-4 sm:grid-cols-6">
            <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">Whose deposits are these?{prev.file.owner_name && <span className="font-normal text-muted"> (the file names {prev.file.owner_name})</span>}</span>
              <select className="field" value={member} onChange={(e) => setMember(e.target.value)}><option value="">Choose…</option>{members.data?.map((m) => <option key={m.id} value={m.id}>{m.display_name}</option>)}</select></label>
            <label className="sm:col-span-3"><span className="mb-1 block text-sm font-medium">Bank{!prev.file.bank_found && <span className="font-normal text-danger"> (not found in the file, please type it)</span>}</span>
              <input className="field" value={bank} onChange={(e) => setBank(e.target.value)} maxLength={80} /></label>
          </div>

          <div className="flex flex-wrap gap-2 text-sm">
            {(Object.keys(prev.counts) as RowStatus[]).map((k) => <Badge key={k} tone={STATUS[k].tone}>{prev.counts[k]} {STATUS[k].text.toLowerCase()}</Badge>)}
            {prev.totals.stated_principal && (prev.totals.matches_stated
              ? <Badge tone="ok">Rows add up to the bank's total of {fmtMoney(prev.totals.stated_principal)}</Badge>
              : <Badge tone="warn">Rows total {fmtMoney(prev.totals.principal)} but the bank's total is {fmtMoney(prev.totals.stated_principal)}</Badge>)}
          </div>

          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="tbl">
              <thead><tr><th>#</th><th>Deposit</th><th className="r">Deposited</th><th className="r">Rate</th><th>Started</th><th>Matures</th><th>What we found</th><th>What to do</th></tr></thead>
              <tbody>{prev.rows.map((r: FdImportRow) => (
                <tr key={r.sr} className={r.status === 'INVALID' ? 'bg-danger-soft/40' : undefined}>
                  <td className="text-muted">{r.sr}</td>
                  <td><div className="num">{r.account_masked ?? '—'}</div><div className="text-xs text-muted">{r.branch ?? ''}</div></td>
                  <td className="r num">{money(r.principal)}<div className="text-xs text-muted">{r.maturity_amount ? `→ ${fmtMoney(r.maturity_amount)}` : ''}</div></td>
                  <td className="r num">{r.interest_rate_pct ? `${r.interest_rate_pct}%` : '—'}</td>
                  <td>{r.start_date ? fmtDate(r.start_date) : '—'}</td><td>{r.maturity_date ? fmtDate(r.maturity_date) : '—'}</td>
                  <td className="max-w-64 !whitespace-normal"><Badge tone={STATUS[r.status].tone}>{STATUS[r.status].text}</Badge>
                    {r.note && <div className="mt-0.5 text-xs text-muted">{r.note}{r.existing ? ` (${r.existing.label})` : ''}</div>}
                    {r.issues.length > 0 && <div className="mt-0.5 text-xs text-danger">{r.issues.join('; ')}</div>}
                    {r.diffs.map((d) => <div key={d.field} className="mt-0.5 text-xs">{d.field}: <span className="text-muted line-through">{d.old ?? '—'}</span> → <b>{d.new ?? '—'}</b></div>)}</td>
                  <td>{r.key && r.allowed.length > 1
                    ? <select aria-label={`Row ${r.sr}`} className="field !w-48 !py-1.5 text-[13px]" value={choice[r.key]} onChange={(e) => setChoice({ ...choice, [r.key as string]: e.target.value as Action })}>{r.allowed.map((a) => <option key={a} value={a}>{ACTION[a]}</option>)}</select>
                    : <span className="text-xs text-muted">Skip</span>}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>

          {prev.not_in_file.length > 0 && <Alert tone="info" title={`${prev.not_in_file.length} deposit(s) you imported before are not in this file`}>They may have matured or been closed at the bank. Nothing is changed here; close them on this page if so: {prev.not_in_file.map((x) => `${x.label} ending ${x.account_last4 ?? '—'}`).join(', ')}.</Alert>}
          {save.isError && <Alert tone="error">{problemMessage(save.error)}</Alert>}
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" loading={save.isPending} disabled={!member || !bank.trim() || apply.length === 0} onClick={() => save.mutate()}>
              Import {apply.length} deposit{apply.length === 1 ? '' : 's'}
            </Button>
            <span className="text-xs text-muted">{n('ADD')} new · {n('UPDATE')} updated · {n('LINK')} linked · {prev.rows.length - apply.length} skipped. Nothing is deleted.</span>
          </div>
        </div>
      )}
    </Card>
  )
}
