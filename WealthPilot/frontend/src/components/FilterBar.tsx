import { useQuery } from '@tanstack/react-query'
import { Filter, X } from 'lucide-react'
import { getMembers, getPlatforms } from '@/lib/portfolioApi'

import { NO_FILTER, type Filters } from '@/lib/filters'

/** Member and platform pickers shared by every list. Ids are what you filter on. */
export function FilterBar({ value, onChange, members = true, platforms = true, extra }: { value: Filters; onChange: (f: Filters) => void; members?: boolean; platforms?: boolean; extra?: React.ReactNode }) {
  const m = useQuery({ queryKey: ['members'], queryFn: getMembers, enabled: members })
  const p = useQuery({ queryKey: ['platforms'], queryFn: getPlatforms, enabled: platforms })
  const active = !!(value.member || value.platform)
  return (
    <div className="mb-4 flex flex-wrap items-center gap-3">
      <span className="flex items-center gap-1.5 text-sm font-medium text-muted"><Filter className="size-4" />Filter</span>
      {members && (
        <select aria-label="Member" className="field max-w-48" value={value.member} onChange={(e) => onChange({ ...value, member: e.target.value })}>
          <option value="">All members</option>{m.data?.map((x) => <option key={x.id} value={x.id}>{x.display_name}</option>)}
        </select>
      )}
      {platforms && (
        <select aria-label="Platform" className="field max-w-48" value={value.platform} onChange={(e) => onChange({ ...value, platform: e.target.value })}>
          <option value="">All platforms</option>{p.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
      )}
      {extra}
      {active && <button type="button" className="inline-flex items-center gap-1 text-sm font-semibold text-primary hover:underline" onClick={() => onChange(NO_FILTER)}><X className="size-3.5" />Clear filters</button>}
    </div>
  )
}
