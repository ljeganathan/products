import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Plus, Trash2, UserCog } from 'lucide-react'
import { useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, PageHeader } from '@/components/ui/kit'
import { grantAccess, getAccess, removeAccess, resetPassword, ROLE_TEXT, updateAccess, type AccessRow } from '@/lib/authApi'
import { fmtDate } from '@/lib/format'
import { problemMessage } from '@/lib/importsApi'
import { getMembers } from '@/lib/portfolioApi'

function AccessForm({ row, onDone }: { row?: AccessRow; onDone: () => void }) {
  const qc = useQueryClient()
  const members = useQuery({ queryKey: ['members'], queryFn: getMembers })
  const [f, setF] = useState({ email: row?.email ?? '', role: row?.role ?? 'VIEWER', limited: row ? row.scope === 'LISTED' : false, ids: new Set(row?.member_ids ?? []), pw: '' })
  const save = useMutation({
    mutationFn: () => {
      const scope = f.limited ? 'LISTED' : 'ALL'
      const body: Record<string, unknown> = { role: f.limited ? 'VIEWER' : f.role, scope, member_ids: f.limited ? [...f.ids] : [] }
      return row ? updateAccess(row.id, body) : grantAccess({ ...body, email: f.email, initial_password: f.pw })
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['access'] }); onDone() },
  })
  const toggle = (id: string) => { const n = new Set(f.ids); if (n.has(id)) n.delete(id); else n.add(id); setF({ ...f, ids: n }) }
  const valid = (row || (f.email.includes('@') && f.pw.length >= 10)) && (!f.limited || f.ids.size > 0)
  return (
    <Card className="mb-5">
      <CardHeader title={row ? `Change access for ${row.email}` : 'Give someone access'} hint={row ? undefined : 'You set a temporary password and tell them. They will be asked to choose their own when they first sign in.'} />
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); if (valid) save.mutate() }}>
        {!row && <label className="text-sm"><span className="mb-1 block font-medium">Their email</span><input className="field" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>}
        {!row && <label className="text-sm"><span className="mb-1 block font-medium">Temporary password</span><input className="field" type="text" autoComplete="off" value={f.pw} onChange={(e) => setF({ ...f, pw: e.target.value })} placeholder="at least 10 characters" /></label>}
        <fieldset className="sm:col-span-2"><legend className="mb-1 text-sm font-medium">What can they see?</legend>
          <label className="mr-6 inline-flex items-center gap-2 text-sm"><input type="radio" checked={!f.limited} onChange={() => setF({ ...f, limited: false })} />Everything in the family</label>
          <label className="inline-flex items-center gap-2 text-sm"><input type="radio" checked={f.limited} onChange={() => setF({ ...f, limited: true })} />Only chosen members (view only)</label>
          {f.limited && <div className="mt-2 flex flex-wrap gap-3 rounded-lg bg-slate-50 p-3">{members.data?.map((m) => <label key={m.id} className="inline-flex items-center gap-2 text-sm"><input type="checkbox" checked={f.ids.has(m.id)} onChange={() => toggle(m.id)} />{m.display_name}</label>)}
            <p className="w-full text-xs text-muted">They will see these members' funds, transactions, returns and SIPs. Goals, fixed deposits, imports and settings stay hidden from them.</p></div>}
        </fieldset>
        {!f.limited && <label className="sm:col-span-2 text-sm"><span className="mb-1 block font-medium">Role</span>
          <select className="field" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value as AccessRow['role'] })}>{Object.entries(ROLE_TEXT).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
        {save.isError && <div className="sm:col-span-2"><Alert tone="error">{problemMessage(save.error)}</Alert></div>}
        <div className="flex gap-2 sm:col-span-2"><Button type="submit" disabled={!valid} loading={save.isPending}>{row ? 'Save' : 'Give access'}</Button><Button type="button" variant="ghost" onClick={onDone}>Cancel</Button></div>
      </form>
    </Card>
  )
}

function ResetForm({ row, onDone }: { row: AccessRow; onDone: () => void }) {
  const [pw, setPw] = useState('')
  const reset = useMutation({ mutationFn: () => resetPassword(row.id, pw), onSuccess: onDone })
  return (
    <Card className="mb-5">
      <CardHeader title={`New temporary password for ${row.email}`} hint="They are signed out everywhere and must choose their own password next time." />
      <div className="flex flex-wrap items-end gap-3">
        <input className="field w-72" type="text" autoComplete="off" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="at least 10 characters" />
        <Button disabled={pw.length < 10} loading={reset.isPending} onClick={() => reset.mutate()}>Set password</Button><Button variant="ghost" onClick={onDone}>Cancel</Button>
      </div>
      {reset.isError && <div className="mt-3"><Alert tone="error">{problemMessage(reset.error)}</Alert></div>}
    </Card>
  )
}

export function Access() {
  const qc = useQueryClient()
  const [mode, setMode] = useState<null | { k: 'new' } | { k: 'edit'; row: AccessRow } | { k: 'reset'; row: AccessRow }>(null)
  const q = useQuery({ queryKey: ['access'], queryFn: getAccess })
  const members = useQuery({ queryKey: ['members'], queryFn: getMembers })
  const act = useMutation({ mutationFn: (v: { id: string; kind: 'disable' | 'enable' | 'remove' }) => v.kind === 'remove' ? removeAccess(v.id) : updateAccess(v.id, { is_active: v.kind === 'enable' }), onSuccess: () => qc.invalidateQueries({ queryKey: ['access'] }) })
  const name = (id: string) => members.data?.find((m) => m.id === id)?.display_name ?? '?'
  return (
    <div>
      <PageHeader title="Users & Access" subtitle="Who can sign in to this WealthPilot, and what each person can see. Only owners can change this." action={<Button icon={<Plus className="size-4" />} onClick={() => setMode({ k: 'new' })}>Add person</Button>} />
      {mode?.k === 'new' && <AccessForm onDone={() => setMode(null)} />}
      {mode?.k === 'edit' && <AccessForm key={mode.row.id} row={mode.row} onDone={() => setMode(null)} />}
      {mode?.k === 'reset' && <ResetForm key={mode.row.id} row={mode.row} onDone={() => setMode(null)} />}
      {(q.error || act.error) && <Alert tone="error">{problemMessage(q.error || act.error)}</Alert>}
      <Card className="overflow-x-auto p-0">
        <table className="tbl">
          <thead><tr><th>Person</th><th>Can do</th><th>Can see</th><th>Last signed in</th><th /></tr></thead>
          <tbody>{q.data?.map((a) => (
            <tr key={a.id}>
              <td className="font-medium">{a.email}<div className="mt-0.5 flex gap-1">{!a.is_active && <Badge tone="bad">Turned off</Badge>}{a.locked && <Badge tone="warn">Locked for a few minutes</Badge>}{a.must_change_password && <Badge tone="info">Has a temporary password</Badge>}</div></td>
              <td className="capitalize">{a.role.toLowerCase()}</td>
              <td className="text-sm">{a.scope === 'ALL' ? 'Everyone in the family' : a.member_ids.map(name).join(', ')}</td>
              <td className="text-sm text-muted">{a.last_login_at ? fmtDate(a.last_login_at) : 'Never'}</td>
              <td className="r whitespace-nowrap">
                <Button size="sm" variant="ghost" icon={<UserCog className="size-4" />} onClick={() => setMode({ k: 'edit', row: a })}>Change</Button>
                <Button size="sm" variant="ghost" icon={<KeyRound className="size-4" />} onClick={() => setMode({ k: 'reset', row: a })}>Reset password</Button>
                <Button size="sm" variant="ghost" onClick={() => act.mutate({ id: a.id, kind: a.is_active ? 'disable' : 'enable' })}>{a.is_active ? 'Turn off' : 'Turn on'}</Button>
                <Button size="sm" variant="ghost" icon={<Trash2 className="size-4" />} onClick={() => { if (confirm(`Remove ${a.email}? They will no longer be able to sign in.`)) act.mutate({ id: a.id, kind: 'remove' }) }}>Remove</Button>
              </td>
            </tr>
          ))}</tbody>
        </table>
      </Card>
      <p className="mt-3 text-xs text-muted">There must always be one active owner. Every change here is recorded in the audit log.</p>
    </div>
  )
}
