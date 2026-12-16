import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Eye, Lock, MessageCircleQuestion, RefreshCw, ShieldCheck, Sparkles } from 'lucide-react'
import { useState } from 'react'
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
  const [insights, setInsights] = useState<AiResult | null>(null)
  const [answer, setAnswer] = useState<AiResult | null>(null)
  const [err, setErr] = useState('')
  const refresh = () => { qc.invalidateQueries({ queryKey: ['ai-status'] }); qc.invalidateQueries({ queryKey: ['ai-history'] }) }
  const sw = useMutation({ mutationFn: setAiEnabled, onSuccess: () => { setErr(''); refresh() }, onError: (e) => setErr(errText(e)) })
  const gen = useMutation({ mutationFn: runInsights, onSuccess: (r) => { setErr(''); setInsights(r); refresh() }, onError: (e) => { setErr(errText(e)); refresh() } })
  const ask = useMutation({ mutationFn: askAi, onSuccess: (r) => { setErr(''); setAnswer(r); refresh() }, onError: (e) => { setErr(errText(e)); refresh() } })
  const s = status.data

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
            {insights?.insights && (
              <div className="space-y-4">
                <p className="text-lg font-semibold">{withNames(insights.insights.headline, insights.names)}</p>
                <ul className="space-y-3">{insights.insights.observations.map((o, i) => (
                  <li key={i} className="rounded-xl border border-border p-4"><div className="mb-1 flex items-center gap-2"><Badge tone={TONE[o.tone]}>{o.tone === 'positive' ? 'Good sign' : o.tone === 'watch' ? 'Worth a look' : 'Note'}</Badge><b>{withNames(o.title, insights.names)}</b></div><p className="text-sm text-muted">{withNames(o.detail, insights.names)}</p></li>
                ))}</ul>
                {insights.insights.questions_for_adviser.length > 0 && (
                  <div><div className="mb-1 text-sm font-semibold">Questions to discuss with an adviser</div><ul className="list-disc pl-5 text-sm text-muted">{insights.insights.questions_for_adviser.map((q, i) => <li key={i}>{withNames(q, insights.names)}</li>)}</ul></div>
                )}
                <p className="text-xs text-muted">{insights.cached ? 'Reused from earlier today · ' : ''}{when(insights.created_at)} · {insights.model} · ESTIMATE. {insights.disclaimer}</p>
              </div>
            )}
          </Card>

          <Card>
            <CardHeader title="Ask a question" hint="About your summarised portfolio only. Write 'Member 1' or 'Goal 2' instead of names: questions with a name, PAN, e-mail or long number are stopped before sending." />
            {me.can_write ? (
              <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (question.trim()) ask.mutate(question) }}>
                <textarea className="field min-h-24" maxLength={500} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. Is my equity share too high for Goal 1, which is 3 years away?" />
                <div className="flex items-center justify-between"><span className="text-xs text-muted">{question.length}/500</span><Button type="submit" variant="primary" loading={ask.isPending} icon={<MessageCircleQuestion className="size-4" />}>Ask</Button></div>
              </form>
            ) : <p className="text-sm text-muted">Only owners and editors can ask questions.</p>}
            {answer && answer.status === 'OK' && (
              <div className="mt-4 rounded-xl bg-slate-50 p-4 text-sm"><Text value={answer.text ?? ''} names={answer.names} /><p className="mt-2 text-xs text-muted">{when(answer.created_at)} · {answer.model} · {answer.disclaimer}</p></div>
            )}
          </Card>

          <Card className="p-0">
            <div className="p-5 pb-2"><CardHeader title="Everything sent so far" hint="Each request is recorded here and cannot be edited or deleted." /></div>
            {history.data && history.data.length > 0 ? (
              <table className="tbl"><thead><tr><th>When</th><th>What</th><th>Result</th><th className="r">Tokens</th></tr></thead>
                <tbody>{history.data.map((h) => (
                  <tr key={h.id}><td className="whitespace-nowrap">{when(h.created_at)}</td><td className="max-w-80"><div className="truncate">{h.feature === 'INSIGHTS' ? 'Portfolio insights' : withNames(h.question ?? 'Question', h.names)}</div></td>
                    <td>{h.status === 'OK' ? <Badge tone="ok">Answered</Badge> : <Badge tone="bad">{h.error_code ?? 'Error'}</Badge>}</td><td className="r num">{h.tokens.prompt != null ? `${h.tokens.prompt} + ${h.tokens.completion}` : '—'}</td></tr>
                ))}</tbody></table>
            ) : <p className="px-5 pb-5 text-sm text-muted">Nothing sent yet.</p>}
          </Card>
        </>
      )}
      {s && s.opted_in && !s.configured && <Alert tone="warning">AI was turned on, but the API key is missing now, so nothing can be sent.</Alert>}
    </div>
  )
}
