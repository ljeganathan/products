import { BarChart3, Briefcase, Landmark, KeyRound, CalendarClock, FileText, Layers, ScrollText, Sparkles, LayoutDashboard, Plug, Receipt, Target, TrendingUp, Upload, Users, type LucideIcon } from 'lucide-react'

export interface NavItem { path: string; label: string; phase: number; blurb: string; icon: LucideIcon; group: string; scoped?: boolean; owner?: boolean }

/** `phase` = the phase in which each section becomes functional. */
export const NAV: NavItem[] = [
  { path: '/', scoped: true, label: 'Dashboard', phase: 4, group: 'Overview', icon: LayoutDashboard, blurb: 'Family portfolio value, gains, XIRR, allocation and goals.' },
  { path: '/family-portfolio', scoped: true, label: 'Family Portfolio', phase: 4, group: 'Overview', icon: Users, blurb: 'Consolidated view across all PANs.' },
  { path: '/investments', scoped: true, label: 'Investments', phase: 4, group: 'Portfolio', icon: Briefcase, blurb: 'Holdings by folio and scheme, platform tagging.' },
  { path: '/fixed-deposits', label: 'Fixed Deposits', phase: 7, group: 'Portfolio', icon: Landmark, blurb: 'Bank FDs, interest and maturity.' },
  { path: '/transactions', scoped: true, label: 'Transactions', phase: 3, group: 'Portfolio', icon: Receipt, blurb: 'Audited transaction ledger.' },
  { path: '/analytics', scoped: true, label: 'Portfolio Analytics', phase: 5, group: 'Portfolio', icon: BarChart3, blurb: 'XIRR, CAGR, FD-style gain and comparison.' },
  { path: '/goals', label: 'Goals & Buckets', phase: 6, group: 'Plan', icon: Target, blurb: 'Goals, targets and progress.' },
  { path: '/goal-allocation', label: 'Goal Allocation', phase: 6, group: 'Plan', icon: Layers, blurb: 'Split units or percentages across goals.' },
  { path: '/wealth-gap', label: 'Wealth Gap Analyzer', phase: 7, group: 'Plan', icon: TrendingUp, blurb: 'Projections, required SIP and wealth gap.' },
  { path: '/ai', label: 'AI Insights', phase: 11, group: 'Plan', icon: Sparkles, blurb: 'Plain-English reading of your portfolio.' },
  { path: '/sip', scoped: true, label: 'SIP Management', phase: 8, group: 'Plan', icon: CalendarClock, blurb: 'SIP tracking and upcoming instalments.' },
  { path: '/imports', label: 'Data Imports', phase: 3, group: 'Data', icon: Upload, blurb: 'Upload MF Central CAS, preview, confirm, roll back.' },
  { path: '/integrations', label: 'Integrations', phase: 4, group: 'Data', icon: Plug, blurb: 'AMFI NAV and future data sources.' },
  { path: '/family-members', scoped: true, label: 'Family Members', phase: 3, group: 'Data', icon: Users, blurb: 'Members and PAN mapping.' },
  { path: '/access', label: 'Users & Access', phase: 8, group: 'Data', icon: KeyRound, owner: true, blurb: 'Who can sign in and what they can see.' },
  { path: '/reports', scoped: true, label: 'Reports', phase: 9, group: 'More', icon: FileText, blurb: 'Capital gains and Excel downloads.' },
  { path: '/audit-log', label: 'Audit Log', phase: 9, group: 'More', icon: ScrollText, owner: true, blurb: 'Who changed what, and when.' },
]
