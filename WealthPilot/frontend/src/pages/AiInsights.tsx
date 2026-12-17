import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, Eye, Lock, MessageCircleQuestion, RefreshCw, ShieldCheck, Sparkles } from 'lucide-react'
import { Fragment, useEffect, useRef, useState } from 'react'
import { useMe } from '@/app/useMe'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader } from '@/components/ui/card'
import { Alert, EmptyState, PageHeader } from '@/components/ui/kit'
import { fmtDate } from '@/lib/format'
import { askAi, getAiHistory, getAiPreview, getAiStatus, runInsights, setAiEnabled, withNames, type AiResult } from '@/lib/aiApi'

const errText = (e: unknown) => (e as { response?: { data?: { title?: string } } })?.response?.data?.title ?? 'Something went wrong'
const TONE = { positive: 'ok', watch: 'warn', neutral: 'neutral' } as const
const when = (iso: string) => new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })

function Text({ value, names }: { value: string; names: Record<string, string> }) {
  // plain text only: the model's words are never rendered as HTML
  return <>{withNames(value, names).split('\n').filter(Boolean).map((l, i) => <p key={i} className="mb-2 last:mb-0">{l}</p>)}</>
}

function InsightsView({ r }: { r: AiResult }) {
  const i = r.insights
  if (!i) return <p className="text-sm text-muted">{r.status === 'ERROR' ? `Not answered (${r.error_code ?? 'error'}).` : 'No content recorded.'}</p>
  return (
    <div className="space-y-4">
      <p className="text-lg font-semibold">{withNames(i.headline, r.names)}</p>
      <ul className="space-y-3">{i.observations.map((o, k) => (
        <li key={k} className="rounded-xl border border-border p-4"><div className="mb-1 flex items-center gap-2"><Badge tone={TONE[o.tone]}>{o.tone === 'positive' ? 'Good sign' : o.tone === 'watch' ? 'Worth a look' : 'Note'}</Badge><b>{withNames(o.title, r.names)}</b></div><p className="text-sm text-muted">{withNames(o.detail, r.names)}</p></li>
      ))}</ul>
      {i.questions_for_adviser.length > 0 && (
        <div><div className="mb-1 text-sm font-semibold">Questions to discuss with an adviser</div><ul className="list-disc pl-5 text-sm text-muted">{i.questions_for_adviser.map((q, k) => <li key={k}>{withNames(q, r.names)}</li>)}</ul></div>
      )}
      <p className="text-xs text-muted">{r.cached ? 'Reused from earlier today · ' : ''}{when(r.created_at)} · {r.model} · ESTIMATE. {r.disclaimer}</p>
    </div>
  )
}

function Preview({ onClose }: { onClose: () => void }) {
  const q = useQuery({ queryKey: ['ai-preview'], queryFn: getAiPreview })
  return (
    <div className="mt-4 rounded-xl border border-border bg-slate-50 p-4">
      <div className="mb-2 flex items-center justify-between"><b className="text-sm">Exactly what would be sent</b><button className="text-sm font-semibold text-primary hover:underline" onClick={onClose}>Hide</button></div>
      {q.isLoading && <p className="text-sm text-muted">Preparing…</p>}
      {q.isError && <Alert tone="info">{errText(q.error)}</Alert>}
      {q.data && (
        <>
          <p className="mb-2 text-xs text-muted">Names are replaced by labels before anything leaves this computer: {Object.entries(q.data.names).map(([a, n]) => `${a} = ${n}`).join(' · ') || 'none'}. This legend stays here.</p>
          <pre className="max-h-72 overflow-auto rounded-lg bg-white p-3 text-xs leading-relaxed">{JSON.stringify(q.data.payload, null, 2)}</pre>
        </>
      )}
    </div>
  )
}

export function AiInsights() {
  const me = useMe()
  const qc = useQueryClient()
  const status = useQuery({ queryKey: ['ai-status'], queryFn: getAiStatus })
  const history = useQuery({ queryKey: ['ai-history'], queryFn: getAiHistory, enabled: !!status.data?.enabled })
  const [showPreview, setShowPreview] = useState(false)
  const [question, setQuestion] = useState('')
  const [fresh, setFresh] = useState<AiResult | null>(null)
  const [openId, setOpenId] = useState<string | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const [err, setErr] = useState('')
  const refresh = () => { qc.invalidateQueries({ queryKey: ['ai-status'] }); qc.invalidateQueries({ queryKey: ['ai-history'] }) }
  const sw = useMutation({ mutationFn: setAiEnabled, onSuccess: () => { setErr(''); refresh() }, onError: (e) => setErr(errText(e)) })
  const gen = useMutation({ mutationFn: runInsights, onSuccess: (r) => { setErr(''); setFresh(r); refresh() }, onError: (e) => { setErr(errText(e)); refresh() } })
  const ask = useMutation({ mutationFn: askAi, onSuccess: () => { setErr(''); setQuestion(''); refresh() }, onError: (e) => { setErr(errText(e)); refresh() } })
  const s = status.data
  // everything below is rebuilt from the saved record, so it is still here after a reload or a sign-out
  const saved = history.data ?? []
  const insights = fresh ?? saved.find((h) => h.feature === 'INSIGHTS' && h.status === 'OK') ?? null
  const chat = saved.filter((h) => h.feature === 'QUESTION').reverse()
  const chatLen = chat.length
  useEffect(() => { if (chatLen) bottom.current?.scrollIntoView({ block: 'nearest' }) }, [chatLen, ask.isPending])

  if (me.scoped) return <div><PageHeader title="AI Insights" /><Card><EmptyState icon={<Lock className="size-6" />} title="Not part of your access">AI Insights summarise the whole family, so they are closed to member-limited accounts.</EmptyState></Card></div>

  return (
    <div className="space-y-6">
      <PageHeader title="AI Insights" subtitle="A plain-English reading of your portfolio, written by an AI model from summarised numbers. It never changes your data." />

      {s && !s.configured && (
        <Alert tone="info" title="AI is not set up on this computer">
          To use it, put an OpenAI API key in the <code>.env</code> file as <code>OPENAI_API_KEY=…</code> and restart the API (<code>docker compose restart api</code>). The key stays on this computer: it is never saved in the database or shown in the app. Until then nothing is ever sent anywhere.
        </Alert>
      )}

      {s && s.configured && !s.opted_in && (
        <Card>
          <CardHeader title="Turn on AI insights" hint="Off by default. Only the family owner can turn it on." />
          <div className="grid gap-4 sm:grid-cols-2">
            <div><div className="mb-1 flex items-center gap-2 text-sm font-semibold"><ShieldCheck className="size-4 text-success" />What is sent</div>
              <ul className="list-disc pl-5 text-sm text-muted"><li>Totals in lakh, rounded to 2 significant figures</li><li>Percentages: asset mix, fund categories, concentration</li><li>Per goal: years left, progress and gap, as "Goal 1", "Goal 2"</li><li>Members as "Member 1", "Member 2"; SIP and FD counts</li></ul></div>
            <div><div className="mb-1 flex items-center gap-2 text-sm font-semibold"><Lock className="size-4 text-danger" />What is never sent</div>
              <ul className="list-disc pl-5 text-sm text-muted">{s.never_sent.map((n) => <li key={n}>{n}</li>)}</ul></div>
          </div>
          <p className="mt-3 text-sm text-muted">Each request goes to {s.provider === 'openai' ? 'OpenAI' : s.provider} (model {s.model}) and is recorded here: exactly what was sent and what came back. Answers are general information, not personal advice. You can turn this off any time.</p>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <Button icon={<Eye className="size-4" />} onClick={() => setShowPreview(!showPreview)}>See exactly what would be sent</Button>
            {me.is_owner ? <Button variant="primary" loading={sw.isPending} onClick={() => sw.mutate(true)}>I understand, turn on</Button> : <span className="text-sm text-muted">Ask the owner to turn this on.</span>}
          </div>
          {showPreview && <Preview onClose={() => setShowPreview(false)} />}
        </Card>
      )}

      {s?.enabled && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-white px-4 py-3 text-sm">
            <span className="flex flex-wrap items-center gap-2"><Badge tone="ok">On</Badge>Since {s.consent?.at ? fmtDate(s.consent.at) : '—'}{s.consent?.by ? ` by ${s.consent.by}` : ''} · {s.calls_today} of {s.daily_limit} requests today · {s.model}</span>
            <span className="flex gap-3"><button className="font-semibold text-primary hover:underline" onClick={() => setShowPreview(!showPreview)}>{showPreview ? 'Hide what is sent' : 'See what is sent'}</button>
              {me.is_owner && <button className="font-semibold text-danger hover:underline" onClick={() => { if (confirm('Turn AI insights off? Nothing more will be sent.')) sw.mutate(false) }}>Turn off</button>}</span>
          </div>
          {showPreview && <Preview onClose={() => setShowPreview(false)} />}
          {err && <Alert tone="error">{err}</Alert>}

          <Card>
            <CardHeader title="Portfolio insights" hint="A summary of mix, concentration, goals, SIPs and deposits. Today's identical summary is reused instead of asking again."
              action={me.can_write ? <Button variant="primary" loading={gen.isPending} icon={insights ? <RefreshCw className="size-4" /> : <Sparkles className="size-4" />} onClick={() => gen.mutate(!!insights)}>{insights ? 'Ask again' : 'Generate insights'}</Button> : undefined} />
            {!insights && !gen.isPending && <p className="text-sm text-muted">{me.can_write ? 'Press Generate to read your portfolio.' : 'Only owners and editors can generate new insights.'}</p>}
            {gen.isPending && <p className="text-sm text-muted">Reading your summary… this takes a few seconds.</p>}
            {insights?.insights && <InsightsView r={insights} />}
          </Card>

          <Card>
            <CardHeader title="Ask a question" hint="About your summarised portfolio only. Write 'Member 1' or 'Goal 2' instead of names: questions with a name, PAN, e-mail or long number are stopped before sending." />
            {me.can_write ? (
              <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (question.trim()) ask.mutate(question) }}>
                <textarea className="field min-h-24" maxLength={500} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. Is my equity share too high for Goal 1, which is 3 years away?" />
                <div className="flex items-center justify-between"><span className="text-xs text-muted">{question.length}/500</span><Button type="submit" variant="primary" loading={ask.isPending} icon={<MessageCircleQuestion className="size-4" />}>Ask</Button></div>
              </form>
            ) : <p className="text-sm text-muted">Only owners and editors can ask questions.</p>}
            {(chat.length > 0 || ask.isPending) && (
              <div className="mt-4 max-h-[28rem] space-y-3 overflow-y-auto rounded-xl border border-border bg-slate-50 p-3" aria-live="polite">
                {chat.map((c) => (
                  <Fragment key={c.id}>
                    <div className="flex justify-end"><div className="max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-sm text-white">{withNames(c.question ?? '', c.names)}<div className="mt-1 text-[11px] opacity-75">{when(c.created_at)}</div></div></div>
                    <div className="flex justify-start"><div className="max-w-[85%] rounded-2xl rounded-bl-sm border border-border bg-white px-3.5 py-2 text-sm">
                      {c.status === 'OK' ? <Text value={c.text ?? ''} names={c.names} /> : <span className="text-danger">Not answered ({c.error_code ?? 'error'}). Try again.</span>}
                      <div className="mt-1 text-[11px] text-muted">{c.model}{c.status === 'OK' ? ' · ESTIMATE, not advice' : ''}</div></div></div>
                  </Fragment>
                ))}
                {ask.isPending && <div className="flex justify-start"><div className="rounded-2xl rounded-bl-sm border border-border bg-white px-3.5 py-2 text-sm text-muted">Thinking…</div></div>}
                <div ref={bottom} />
              </div>
            )}
            {chat.length > 0 && <p className="mt-2 text-xs text-muted">{insights?.disclaimer ?? 'General information, not personal investment, tax or legal advice.'} Past questions are kept here; each one is answered on its own, without memory of the earlier ones.</p>}
          </Card>

          <Card className="p-0">
            <div className="p-5 pb-2"><CardHeader title="History" hint="Every request, newest first. Click a row to read the full question and answer. Records cannot be edited or deleted." /></div>
            {history.data && history.data.length > 0 ? (
              <table className="tbl"><thead><tr><th className="w-8" /><th>When</th><th>What</th><th>Result</th><th className="r">Tokens</th></tr></thead>
                <tbody>{history.data.map((h) => {
                  const open = openId === h.id
                  return (
                    <Fragment key={h.id}>
                      <tr className="cursor-pointer hover:bg-slate-50" onClick={() => setOpenId(open ? null : h.id)}>
                        <td><button className="text-muted" aria-expanded={open} aria-label={open ? 'Hide this exchange' : 'Show this exchange'}>{open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}</button></td>
                        <td className="whitespace-nowrap">{when(h.created_at)}</td><td className="max-w-80"><div className="truncate">{h.feature === 'INSIGHTS' ? 'Portfolio insights' : withNames(h.question ?? 'Question', h.names)}</div></td>
                        <td>{h.status === 'OK' ? <Badge tone="ok">Answered</Badge> : <Badge tone="bad">{h.error_code ?? 'Error'}</Badge>}</td><td className="r num">{h.tokens.prompt != null ? `${h.tokens.prompt} + ${h.tokens.completion}` : '—'}</td></tr>
                      {open && (
                        <tr><td /><td colSpan={4} className="bg-slate-50 !whitespace-normal">
                          {h.feature === 'QUESTION' ? (
                            <div className="space-y-2 py-2 text-sm">
                              <div><span className="text-xs font-semibold uppercase text-muted">You asked</span><p>{withNames(h.question ?? '', h.names)}</p></div>
                              <div><span className="text-xs font-semibold uppercase text-muted">Answer</span>{h.status === 'OK' ? <Text value={h.text ?? ''} names={h.names} /> : <p className="text-danger">Not answered ({h.error_code ?? 'error'}).</p>}</div>
                              <p className="text-xs text-muted">{h.model} · ESTIMATE. {h.disclaimer}</p>
                            </div>
                          ) : <div className="py-3"><InsightsView r={h} /></div>}
                        </td></tr>
                      )}
                    </Fragment>
                  )
                })}</tbody></table>
            ) : <p className="px-5 pb-5 text-sm text-muted">Nothing sent yet.</p>}
          </Card>
        </>
      )}
      {s && s.opted_in && !s.configured && <Alert tone="warning">AI was turned on, but the API key is missing now, so nothing can be sent.</Alert>}
    </div>
  )
}
