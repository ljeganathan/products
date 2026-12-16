import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, ShieldCheck } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { MeContext } from './useMe'
import { Button } from '@/components/ui/button'
import { Alert } from '@/components/ui/kit'
import { setUnauthorizedHandler } from '@/lib/api'
import { changePassword, getAuthStatus, getMe, login, logout, setup, type Me } from '@/lib/authApi'
import { problemMessage } from '@/lib/importsApi'

function Shell({ title, subtitle, children }: { title: string; subtitle: ReactNode; children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-surface px-4">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center justify-center gap-3"><img src="/logo-64.png" alt="" className="size-12" /><div className="text-xl font-bold tracking-tight">WealthPilot</div></div>
        <div className="rounded-2xl border border-border bg-white p-7 shadow-sm">
          <h1 className="text-lg font-bold">{title}</h1>
          <p className="mb-5 mt-1 text-sm text-muted">{subtitle}</p>
          {children}
        </div>
        <p className="mt-4 text-center text-xs text-muted">Your data stays on this computer.</p>
      </div>
    </div>
  )
}

function PasswordField({ label, value, onChange, autoComplete, hint }: { label: string; value: string; onChange: (v: string) => void; autoComplete: string; hint?: string }) {
  return (
    <label className="block text-sm"><span className="mb-1 block font-medium">{label}</span>
      <input className="field" type="password" autoComplete={autoComplete} value={value} onChange={(e) => onChange(e.target.value)} />
      {hint && <span className="mt-1 block text-xs text-muted">{hint}</span>}</label>
  )
}

function SetupScreen() {
  const qc = useQueryClient()
  const [email, setEmail] = useState('')
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const go = useMutation({ mutationFn: () => setup(email, pw), onSuccess: () => qc.invalidateQueries() })
  const ok = email.includes('@') && pw.length >= 10 && pw === pw2
  return (
    <Shell title="Create your owner account" subtitle="This is the first time WealthPilot is opened with sign-in turned on. Your existing portfolio and goals stay exactly as they are; this account becomes the owner of them.">
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (ok) go.mutate() }}>
        <label className="block text-sm"><span className="mb-1 block font-medium">Email</span><input className="field" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <PasswordField label="Password" value={pw} onChange={setPw} autoComplete="new-password" hint="At least 10 characters. A few unrelated words works well." />
        <PasswordField label="Type it again" value={pw2} onChange={setPw2} autoComplete="new-password" />
        {pw2 && pw !== pw2 && <p className="text-xs text-danger">The two passwords do not match.</p>}
        {go.isError && <Alert tone="error">{problemMessage(go.error)}</Alert>}
        <Button type="submit" variant="primary" className="w-full" disabled={!ok} loading={go.isPending} icon={<ShieldCheck className="size-4" />}>Create account and continue</Button>
        <p className="text-xs text-muted">Write the password down somewhere safe. If it is lost, it can be reset from the computer this runs on (see docs/phase8).</p>
      </form>
    </Shell>
  )
}

function LoginScreen() {
  const qc = useQueryClient()
  const [email, setEmail] = useState('')
  const [pw, setPw] = useState('')
  const go = useMutation({ mutationFn: () => login(email, pw), onSuccess: () => qc.invalidateQueries({ queryKey: ['me'] }) })
  return (
    <Shell title="Sign in" subtitle="Family mutual funds and goals.">
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); go.mutate() }}>
        <label className="block text-sm"><span className="mb-1 block font-medium">Email</span><input className="field" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus /></label>
        <PasswordField label="Password" value={pw} onChange={setPw} autoComplete="current-password" />
        {go.isError && <Alert tone="error">{problemMessage(go.error)}</Alert>}
        <Button type="submit" variant="primary" className="w-full" disabled={!email || !pw} loading={go.isPending} icon={<KeyRound className="size-4" />}>Sign in</Button>
      </form>
    </Shell>
  )
}

export function ChangePasswordForm({ forced, onDone }: { forced?: boolean; onDone?: () => void }) {
  const [cur, setCur] = useState('')
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const [done, setDone] = useState(false)
  const go = useMutation({ mutationFn: () => changePassword(cur, pw), onSuccess: () => { setDone(true); setCur(''); setPw(''); setPw2(''); onDone?.() } })
  const ok = cur && pw.length >= 10 && pw === pw2
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (ok) go.mutate() }}>
      <PasswordField label={forced ? 'Temporary password you were given' : 'Current password'} value={cur} onChange={setCur} autoComplete="current-password" />
      <PasswordField label="New password" value={pw} onChange={setPw} autoComplete="new-password" hint="At least 10 characters." />
      <PasswordField label="New password again" value={pw2} onChange={setPw2} autoComplete="new-password" />
      {pw2 && pw !== pw2 && <p className="text-xs text-danger">The two passwords do not match.</p>}
      {go.isError && <Alert tone="error">{problemMessage(go.error)}</Alert>}
      {done && !forced && <Alert tone="success">Password changed. Other devices have been signed out.</Alert>}
      <Button type="submit" variant="primary" disabled={!ok} loading={go.isPending}>Change password</Button>
    </form>
  )
}

function ForcedChange({ me }: { me: Me }) {
  const qc = useQueryClient()
  const out = useMutation({ mutationFn: logout, onSuccess: () => qc.invalidateQueries({ queryKey: ['me'] }) })
  return (
    <Shell title="Choose your own password" subtitle={<>You are signed in as <b>{me.email}</b> with a temporary password. Choose a new one to continue.</>}>
      <ChangePasswordForm forced onDone={() => qc.invalidateQueries({ queryKey: ['me'] })} />
      <button type="button" className="mt-4 text-sm text-muted underline" onClick={() => out.mutate()}>Sign out</button>
    </Shell>
  )
}

/** Wraps the whole app: shows setup on first run, sign-in when signed out, otherwise the app. */
export function AuthGate({ children }: { children: ReactNode }) {
  const qc = useQueryClient()
  useEffect(() => setUnauthorizedHandler(() => { qc.invalidateQueries({ queryKey: ['me'] }) }), [qc])
  const status = useQuery({ queryKey: ['auth-status'], queryFn: getAuthStatus, retry: false })
  const needsSetup = status.data?.setup_required ?? false
  const me = useQuery({
    queryKey: ['me'], retry: false, enabled: status.isSuccess && !needsSetup,
    queryFn: async () => { try { return await getMe() } catch (e) { if ((e as { response?: { status?: number } }).response?.status === 401) return null; throw e } },
  })
  if (status.isError) return <Shell title="Cannot reach the server" subtitle="Check that WealthPilot is running (docker compose up), then reload this page."><Button onClick={() => location.reload()}>Reload</Button></Shell>
  if (status.isLoading || (!needsSetup && me.isLoading)) return <div className="flex min-h-screen items-center justify-center text-sm text-muted">Loading…</div>
  if (needsSetup) return <SetupScreen />
  if (me.isError) return <Shell title="Something went wrong" subtitle={problemMessage(me.error)}><Button onClick={() => me.refetch()}>Try again</Button></Shell>
  if (!me.data) return <LoginScreen />
  if (me.data.must_change_password) return <ForcedChange me={me.data} />
  return <MeContext.Provider value={me.data}>{children}</MeContext.Provider>
}
