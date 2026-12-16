import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { AuthGate } from '@/app/Auth'
import { Layout } from '@/app/Layout'
import { NAV } from '@/app/nav'
import { Dashboard } from '@/pages/Dashboard'
import { Analytics } from '@/pages/Analytics'
import { FamilyMembers } from '@/pages/FamilyMembers'
import { FamilyPortfolio } from '@/pages/FamilyPortfolio'
import { Integrations } from '@/pages/Integrations'
import { Imports } from '@/pages/Imports'
import { Investments } from '@/pages/Investments'
import { Access } from '@/pages/Access'
import { AiInsights } from '@/pages/AiInsights'
import { AuditLog } from '@/pages/AuditLog'
import { Reports } from '@/pages/Reports'
import { Account } from '@/pages/Account'
import { FixedDeposits } from '@/pages/FixedDeposits'
import { SipPage } from '@/pages/Sip'
import { WealthGap } from '@/pages/WealthGap'
import { Placeholder } from '@/pages/Placeholder'
import { Transactions } from '@/pages/Transactions'
import { GoalAllocation } from '@/pages/GoalAllocation'
import { Goals } from '@/pages/Goals'
import './index.css'

const queryClient = new QueryClient()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <AuthGate>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Dashboard />} />
            <Route path="/imports" element={<Imports />} />
            <Route path="/transactions" element={<Transactions />} />
            <Route path="/investments" element={<Investments />} />
            <Route path="/family-members" element={<FamilyMembers />} />
            <Route path="/family-portfolio" element={<FamilyPortfolio />} />
            <Route path="/integrations" element={<Integrations />} />
            <Route path="/analytics" element={<Analytics />} />
            <Route path="/goals" element={<Goals />} />
            <Route path="/goal-allocation" element={<GoalAllocation />} />
            <Route path="/fixed-deposits" element={<FixedDeposits />} />
            <Route path="/wealth-gap" element={<WealthGap />} />
            <Route path="/sip" element={<SipPage />} />
            <Route path="/access" element={<Access />} />
            <Route path="/ai" element={<AiInsights />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/audit-log" element={<AuditLog />} />
            <Route path="/account" element={<Account />} />
            {NAV.filter((n) => !['/', '/imports', '/transactions', '/investments', '/family-members', '/family-portfolio', '/integrations', '/analytics', '/goals', '/goal-allocation', '/fixed-deposits', '/wealth-gap', '/sip', '/access', '/reports', '/audit-log', '/ai'].includes(n.path)).map((n) => (
              <Route key={n.path} path={n.path} element={<Placeholder />} />
            ))}
            <Route path="*" element={<Placeholder />} />
          </Route>
        </Routes>
      </BrowserRouter>
      </AuthGate>
    </QueryClientProvider>
  </StrictMode>,
)
