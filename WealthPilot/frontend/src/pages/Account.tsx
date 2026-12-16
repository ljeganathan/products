import { ChangePasswordForm } from '@/app/Auth'
import { useMe } from '@/app/useMe'
import { Card, CardHeader } from '@/components/ui/card'
import { PageHeader } from '@/components/ui/kit'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { ROLE_TEXT } from '@/lib/authApi'
import { getSessions, revokeOthers, revokeSession } from '@/lib/reportsApi'

const when = (iso: string) => new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
const device = (ua: string | null) => (ua ? (/Edg\//.test(ua) ? 'Edge' : /Chrome\//.test(ua) ? 'Chrome' : /Firefox\//.test(ua) ? 'Firefox' : /Safari\//.test(ua) ? 'Safari' : 'Browser') + (/Windows/.test(ua) ? ' on Windows' : /Android/.test(ua) ? ' on Android' : /iPhone|iPad/.test(ua) ? ' on iOS' : /Mac OS/.test(ua) ? ' on Mac' : '') : 'Unknown device')

function Sessions() {
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['sessions'], queryFn: getSessions })
  const done = () => qc.invalidateQueries({ queryKey: ['sessions'] })
  const one = useMutation({ mutationFn: revokeSession, onSuccess: done })
  const others = useMutation({ mutationFn: revokeOthers, onSuccess: done })
  const rows = list.data ?? []
  return (
    <Card className="mt-5">
      <CardHeader title="Where you are signed in" hint="If you do not recognise one, sign it out and change your password."
        action={rows.length > 1 ? <Button size="sm" loading={others.isPending} onClick={() => others.mutate()}>Sign out everywhere else</Button> : undefined} />
      <ul className="divide-y divide-border">
        {rows.map((r) => (
          <li key={r.id} className="flex items-center justify-between gap-3 py-2.5 text-sm">
            <div><div className="font-medium">{device(r.device)} {r.current && <Badge tone="ok">This device</Badge>}</div>
              <div className="text-xs text-muted">Signed in {when(r.signed_in)} · last active {when(r.last_used)}{r.ip ? ` · ${r.ip}` : ''}</div></div>
            {!r.current && <Button size="sm" loading={one.isPending && one.variables === r.id} onClick={() => one.mutate(r.id)}>Sign out</Button>}
          </li>
        ))}
      </ul>
    </Card>
  )
}

export function Account() {
  const me = useMe()
  return (
    <div className="max-w-xl">
      <PageHeader title="Your account" subtitle={me.email ?? 'Sign-in is turned off'} />
      <Card className="mb-5">
        <CardHeader title="Your access" />
        <p className="text-sm">{ROLE_TEXT[me.role]}.</p>
        <p className="mt-1 text-sm text-muted">{me.scoped ? `You can see: ${me.visible_members.map((m) => m.name).join(', ')}.` : 'You can see every family member.'}</p>
      </Card>
      {me.auth_enabled && <Card><CardHeader title="Change password" hint="Other devices signed in with this account will be signed out." /><ChangePasswordForm /></Card>}
      {me.auth_enabled && <Sessions />}
    </div>
  )
}
