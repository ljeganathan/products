import { useQuery } from '@tanstack/react-query'
import { Receipt } from 'lucide-react'
import { useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { EmptyState, PageHeader } from '@/components/ui/kit'
import { fmtDate, fmtMoney, fmtUnits } from '@/lib/format'
import { TXN_TYPES } from '@/lib/importsApi'
import { getMembers, getTxns } from '@/lib/portfolioApi'

const OUT = ['PURCHASE', 'SIP_PURCHASE', 'SWITCH_IN', 'STP_IN']
const toneOf = (t: string) => (OUT.includes(t) ? 'info' : t === 'REDEMPTION' || t === 'SWITCH_OUT' || t === 'SWP' ? 'warn' : 'neutral') as 'info' | 'warn' | 'neutral'

export function Transactions() {
  const [offset, setOffset] = useState(0)
  const [member, setMember] = useState('')
  const [type, setType] = useState('')
  const members = useQuery({ queryKey: ['members'], queryFn: getMembers })
  const q = useQuery({ queryKey: ['txns', offset, member, type], queryFn: () => getTxns(offset, member, type) })
  const empty = q.data && q.data.total === 0
  return (
    <div>
      <PageHeader title="Transactions" subtitle="Every purchase, SIP, redemption and switch in your ledger, across all family members." />
      <div className="mb-4 flex flex-wrap gap-3">
        <select className="field max-w-52" value={member} onChange={(e) => { setMember(e.target.value); setOffset(0) }}>
          <option value="">All members</option>{members.data?.map((m) => <option key={m.id} value={m.id}>{m.display_name}</option>)}
        </select>
        <select className="field max-w-52" value={type} onChange={(e) => { setType(e.target.value); setOffset(0) }}>
          <option value="">All types</option>{TXN_TYPES.map((t) => <option key={t} value={t}>{t.replace('_', ' ').toLowerCase()}</option>)}
        </select>
      </div>
      <Card className="overflow-x-auto p-0">
        {empty ? <EmptyState icon={<Receipt className="size-6" />} title="No transactions yet">Import a CAS statement under Data Imports to see them here.</EmptyState> : (
          <table className="tbl">
            <thead><tr><th>Date</th><th>Member</th><th>Scheme</th><th>Type</th><th className="r">Units</th><th className="r">NAV</th><th className="r">Amount</th></tr></thead>
            <tbody>
              {q.data?.items.map((t) => (
                <tr key={t.id}>
                  <td className="whitespace-nowrap">{fmtDate(t.date)}</td><td>{t.member}</td>
                  <td className="max-w-80 truncate font-medium" title={t.description}>{t.scheme}</td>
                  <td><Badge tone={toneOf(t.type)}>{t.type.replace('_', ' ').toLowerCase()}</Badge></td>
                  <td className="r num">{fmtUnits(t.units)}</td><td className="r num">{t.nav ?? '—'}</td><td className="r num font-medium">{fmtMoney(t.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {!empty && (
          <div className="flex items-center gap-3 border-t border-border p-3 text-xs text-muted">
            <Button size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>Previous</Button>
            <span>{q.data ? `${offset + 1}–${Math.min(offset + 50, q.data.total)} of ${q.data.total}` : ''}</span>
            <Button size="sm" disabled={!q.data || offset + 50 >= q.data.total} onClick={() => setOffset(offset + 50)}>Next</Button>
          </div>
        )}
      </Card>
    </div>
  )
}
