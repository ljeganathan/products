import { AlertCircle, CheckCircle2, Info, TriangleAlert, Check } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export function PageHeader({ title, subtitle, action }: { title: string; subtitle?: ReactNode; action?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 max-w-2xl text-sm text-muted">{subtitle}</p>}
      </div>
      {action}
    </div>
  )
}

const ALERT = {
  info: { box: 'border-info/25 bg-info-soft text-info', Icon: Info },
  success: { box: 'border-success/25 bg-success-soft text-success', Icon: CheckCircle2 },
  warning: { box: 'border-warning/30 bg-warning-soft text-warning', Icon: TriangleAlert },
  error: { box: 'border-danger/30 bg-danger-soft text-danger', Icon: AlertCircle },
}
export function Alert({ tone = 'info', title, children, className }: { tone?: keyof typeof ALERT; title?: string; children?: ReactNode; className?: string }) {
  const { box, Icon } = ALERT[tone]
  return (
    <div role={tone === 'error' ? 'alert' : undefined} className={cn('flex gap-3 rounded-lg border p-3.5 text-sm', box, className)}>
      <Icon className="mt-0.5 size-4 shrink-0" />
      <div className="min-w-0 text-foreground">
        {title && <div className="font-semibold">{title}</div>}
        {children && <div className={cn(title && 'mt-0.5', 'text-[13px] text-slate-700')}>{children}</div>}
      </div>
    </div>
  )
}

export function Stat({ label, value, sub, tone, icon }: { label: string; value: ReactNode; sub?: ReactNode; tone?: 'ok' | 'bad' | 'warn'; icon?: ReactNode }) {
  const color = tone === 'ok' ? 'text-success' : tone === 'bad' ? 'text-danger' : tone === 'warn' ? 'text-warning' : 'text-foreground'
  return (
    <div className="rounded-xl border border-border bg-card p-4 shadow-(--shadow-card)">
      <div className="flex items-center justify-between text-[12px] font-semibold uppercase tracking-wide text-muted">{label}{icon}</div>
      <div className={cn('num mt-1.5 text-2xl font-bold', color)}>{value}</div>
      {sub && <div className="mt-0.5 text-xs text-muted">{sub}</div>}
    </div>
  )
}

export function EmptyState({ icon, title, children, action }: { icon: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center px-6 py-12 text-center">
      <div className="mb-3 grid size-12 place-items-center rounded-full bg-primary-soft text-primary">{icon}</div>
      <div className="text-base font-semibold">{title}</div>
      {children && <p className="mt-1 max-w-md text-sm text-muted">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function Stepper({ steps, current }: { steps: string[]; current: number }) {
  return (
    <ol className="flex flex-wrap items-center gap-2">
      {steps.map((s, i) => {
        const done = i < current
        const active = i === current
        return (
          <li key={s} className="flex items-center gap-2">
            <span className={cn('grid size-6 place-items-center rounded-full text-xs font-bold', done ? 'bg-success text-white' : active ? 'bg-primary text-white' : 'bg-slate-200 text-slate-600')}>
              {done ? <Check className="size-3.5" /> : i + 1}
            </span>
            <span className={cn('text-sm', active ? 'font-semibold' : done ? 'text-foreground' : 'text-muted')}>{s}</span>
            {i < steps.length - 1 && <span className="mx-1 h-px w-6 bg-border-strong" />}
          </li>
        )
      })}
    </ol>
  )
}
