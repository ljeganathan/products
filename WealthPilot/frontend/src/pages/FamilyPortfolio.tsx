import { useQuery } from '@tanstack/react-query'
import { Users } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { EmptyState, PageHeader, Stat } from '@/components/ui/kit'
import { fmtCompact, fmtMoney, fmtPct, signTone } from '@/lib/format'
import { getOverview, getSummary, getValuation } from '@/lib/portfolioApi'

export function FamilyPortfolio() {
  const sum = useQuery({ queryKey: ['summary'], queryFn: getSummary })
  const val = useQuery({ queryKey: ['valuation', false], queryFn: () => getValuation(false) })
  const ov = useQuery({ queryKey: ['overview'], queryFn: getOverview })
  const fdByMember = Object.fromEntries((ov.data?.by_member ?? []).map((m) => [m.name, m]))
  const members = sum.data?.by_member ?? []
  return (
    <div className="space-y-6">
      <PageHeader title="Family Portfolio" subtitle="All PANs combined, member by member." />
      {members.length === 0 ? <Card><EmptyState icon={<Users className="size-6" />} title="No family holdings yet">Import a statement for each family member to build the combined view.</EmptyState></Card> : members.map((m) => (
        <section key={m.name} className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-lg font-bold">{m.name}</h2>
            <span className="text-sm text-muted">{m.share_pct}% of the family portfolio</span>
          </div>
          <div className={`grid gap-3 ${Number(fdByMember[m.name]?.fixed_deposits) > 0 ? 'sm:grid-cols-4' : 'sm:grid-cols-3'}`}>
            <Stat label="Value" value={fmtCompact(m.value)} sub={fmtMoney(m.value)} />
            <Stat label="Invested" value={fmtCompact(m.invested)} />
            <Stat label="Absolute gain" value={fmtCompact(m.gain)} tone={signTone(m.gain)} sub={fmtPct(m.gain_pct)} />
            {Number(fdByMember[m.name]?.fixed_deposits) > 0 && <Stat label="Fixed deposits" value={fmtCompact(fdByMember[m.name].fixed_deposits)} sub={`Total with funds ${fmtCompact(fdByMember[m.name].total)}`} />}
          </div>
          <Card className="overflow-x-auto p-0">
            <table className="tbl">
              <thead><tr><th>Fund</th><th className="r">Value</th><th className="r">Absolute gain</th><th>Platform</th></tr></thead>
              <tbody>{val.data?.filter((h) => h.member === m.name).map((h) => (
                <tr key={h.id}><td className="max-w-96 truncate font-medium" title={h.scheme}>{h.scheme}</td><td className="r num">{fmtMoney(h.market_value)}</td>
                  <td className="r"><Badge tone={signTone(h.gain)}>{fmtPct(h.gain_pct)}</Badge></td><td className="text-muted">{h.platform ?? '—'}</td></tr>
              ))}</tbody>
            </table>
          </Card>
        </section>
      ))}
    </div>
  )
}
