import { Hourglass } from 'lucide-react'
import { useLocation } from 'react-router-dom'
import { NAV } from '@/app/nav'
import { Card } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { EmptyState, PageHeader } from '@/components/ui/kit'

/** Honest placeholder: no sample data is ever shown as if it were real. */
export function Placeholder() {
  const { pathname } = useLocation()
  const item = NAV.find((n) => n.path === pathname)
  return (
    <div>
      <PageHeader title={item?.label ?? 'Not found'} subtitle={item?.blurb} />
      <Card><EmptyState icon={<Hourglass className="size-6" />} title="Coming soon">This section is built in a later phase. <Badge className="ml-1">Planned: Phase {item?.phase}</Badge></EmptyState></Card>
    </div>
  )
}
