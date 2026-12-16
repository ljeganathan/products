import { useMutation, useQueryClient } from '@tanstack/react-query'
import { LogOut, UserCircle } from 'lucide-react'
import { Link, NavLink, Outlet } from 'react-router-dom'
import { useMe } from './useMe'
import { logout } from '@/lib/authApi'
import { NAV } from './nav'
import { cn } from '@/lib/utils'

const CURRENT_PHASE = 11
const GROUPS = ['Overview', 'Portfolio', 'Plan', 'Data', 'More']

export function Layout() {
  const me = useMe()
  const qc = useQueryClient()
  const out = useMutation({ mutationFn: logout, onSuccess: () => { qc.clear(); location.assign('/') } })
  const visible = NAV.filter((n) => (!me.scoped || n.scoped) && (!n.owner || me.is_owner))
  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 flex h-screen w-64 shrink-0 flex-col bg-sidebar px-3 py-5 text-sidebar-text">
        <div className="mb-6 flex items-center gap-2.5 px-3">
          <img src="/logo-64.png" alt="" className="size-10 shrink-0" />
          <div className="leading-tight"><div className="text-base font-bold tracking-tight text-white">WealthPilot</div><div className="text-[11px] text-[#e6c24a]">Family mutual funds</div></div>
        </div>
        <nav className="flex-1 space-y-4 overflow-y-auto">
          {GROUPS.filter((g) => visible.some((n) => n.group === g)).map((g) => (
            <div key={g}>
              <div className="mb-1 px-3 text-[10.5px] font-semibold uppercase tracking-widest text-sidebar-text/50">{g}</div>
              {visible.filter((n) => n.group === g).map((n) => (
                <NavLink key={n.path} to={n.path} end={n.path === '/'}
                  className={({ isActive }) => cn('flex items-center gap-3 rounded-lg px-3 py-2 text-[13.5px] font-medium transition-colors hover:bg-sidebar-active hover:text-white', isActive && 'bg-sidebar-active text-white shadow-[inset_3px_0_0_0_#2dd4bf]')}>
                  <n.icon className="size-4.5 shrink-0" />
                  <span className="flex-1">{n.label}</span>
                  {n.phase > CURRENT_PHASE && <span className="rounded bg-white/10 px-1.5 py-0.5 text-[10px] font-semibold text-sidebar-text">Soon</span>}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
        {me.auth_enabled && (
          <div className="mt-3 border-t border-white/10 px-3 pt-3">
            <Link to="/account" className="flex items-center gap-2.5 rounded-lg py-1.5 text-sm hover:text-white" title="Account and password">
              <UserCircle className="size-5 shrink-0" /><span className="min-w-0 flex-1"><span className="block truncate text-[13px] font-medium text-white">{me.email}</span><span className="block text-[11px] capitalize text-sidebar-text/70">{me.role.toLowerCase()}{me.scoped ? ' · limited view' : ''}{!me.can_write ? ' · view only' : ''}</span></span>
            </Link>
            <button type="button" onClick={() => out.mutate()} className="mt-1 flex w-full items-center gap-2 rounded-lg px-1 py-1.5 text-[13px] text-sidebar-text hover:text-white"><LogOut className="size-4" />Sign out</button>
          </div>
        )}
      </aside>
      <main className="min-w-0 flex-1 px-10 py-8"><div className="mx-auto max-w-6xl"><Outlet /></div></main>
    </div>
  )
}
