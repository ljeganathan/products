import { Badge } from '@/components/ui/badge'
import { fmtPct, signTone } from '@/lib/format'

const TODAY = Date.now() // read once when the page loads

const held = (days: number) => {
  const total = Math.round(days / 30.44)
  const y = Math.floor(total / 12)
  const m = total % 12
  return [y ? `${y} yr` : '', m ? `${m} mo` : ''].filter(Boolean).join(' ') || `${days} days`
}

/** Yearly return (XIRR) for one fund: how long it was held, and how it compares with the family's FD average. */
export function YearlyReturn({ xirr, firstDate, fdRate }: { xirr: string | null | undefined; firstDate: string | null | undefined; fdRate: string | null | undefined }) {
  if (!xirr || !firstDate) return <>—</>
  const days = Math.max(0, Math.floor((TODAY - new Date(firstDate).getTime()) / 86_400_000))
  if (days < 365) {
    return (
      <div title={`Held ${held(days)}. A yearly rate over less than a year is not reliable, so use the absolute gain.`}>
        <Badge tone="neutral">Too early</Badge>
        <div className="mt-0.5 text-xs text-muted">held {held(days)}</div>
      </div>
    )
  }
  const diff = fdRate ? Number(xirr) - Number(fdRate) : null
  return (
    <div>
      <Badge tone={signTone(xirr)}>{fmtPct(xirr)}</Badge>
      <div className="mt-0.5 text-xs text-muted">
        held {held(days)}
        {diff != null && (
          <span className={diff >= 0 ? 'ml-1 font-semibold text-success' : 'ml-1 font-semibold text-danger'} title={`Against your fixed deposits' average of ${fdRate}% a year`}>
            {diff >= 0 ? '▲' : '▼'} {Math.abs(diff).toFixed(1)} pts vs FD
          </span>
        )}
      </div>
    </div>
  )
}
