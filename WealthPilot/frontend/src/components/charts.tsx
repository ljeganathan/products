import { Area, AreaChart, Line, LineChart, CartesianGrid, Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { fmtCompact, fmtDate, fmtMoney } from '@/lib/format'
import type { Slice } from '@/lib/portfolioApi'

const PALETTE = ['#0d6e66', '#6366f1', '#d9a406', '#0284c7', '#e11d48', '#7c3aed', '#16a34a', '#94a3b8']

// Chart geometry only: values are converted with Number() purely to draw; every displayed amount stays an exact string.
export function ValueChart({ points }: { points: { date: string; value: string; invested: string }[] }) {
  const data = points.map((p) => ({ date: p.date, value: Number(p.value), invested: Number(p.invested), vs: p.value, is: p.invested }))
  return (
    <ResponsiveContainer width="100%" height={280}>
      <AreaChart data={data} margin={{ left: 4, right: 12, top: 8 }}>
        <defs>
          <linearGradient id="gv" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#0d6e66" stopOpacity={0.28} /><stop offset="100%" stopColor="#0d6e66" stopOpacity={0.02} /></linearGradient>
        </defs>
        <CartesianGrid stroke="#e3e8f0" vertical={false} />
        <XAxis dataKey="date" tickFormatter={(d: string) => fmtDate(d).slice(3)} minTickGap={48} tick={{ fontSize: 12, fill: '#5b6678' }} axisLine={false} tickLine={false} />
        <YAxis tickFormatter={(v: number) => fmtCompact(String(Math.round(v)))} width={74} tick={{ fontSize: 12, fill: '#5b6678' }} axisLine={false} tickLine={false} />
        <Tooltip content={({ active, payload }) => active && payload?.length ? (
          <div className="rounded-lg border border-border bg-white p-3 text-xs shadow-lg">
            <div className="mb-1 font-semibold">{fmtDate(payload[0].payload.date)}</div>
            <div className="flex justify-between gap-6"><span className="text-muted">Value</span><span className="num font-semibold">{fmtMoney(payload[0].payload.vs)}</span></div>
            <div className="flex justify-between gap-6"><span className="text-muted">Net invested</span><span className="num">{fmtMoney(payload[0].payload.is)}</span></div>
          </div>) : null} />
        <Area isAnimationActive={false} type="monotone" dataKey="invested" name="Net invested" stroke="#8a95a8" strokeDasharray="5 4" strokeWidth={2} fill="none" dot={false} />
        <Area isAnimationActive={false} type="monotone" dataKey="value" name="Value" stroke="#0d6e66" strokeWidth={2.5} fill="url(#gv)" dot={false} />
        <Legend verticalAlign="top" align="right" height={28} iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
      </AreaChart>
    </ResponsiveContainer>
  )
}

export function Donut({ slices, colorFor }: { slices: Slice[]; colorFor?: (name: string, i: number) => string }) {
  const color = colorFor ?? ((_: string, i: number) => PALETTE[i % PALETTE.length])
  const data = slices.map((s) => ({ name: s.name, value: Number(s.value) }))
  return (
    <ResponsiveContainer width="100%" height={200}>
      <PieChart>
        <Pie isAnimationActive={false} data={data} dataKey="value" nameKey="name" innerRadius={58} outerRadius={88} paddingAngle={2} stroke="none">
          {data.map((d, i) => <Cell key={d.name} fill={color(d.name, i)} />)}
        </Pie>
        <Tooltip formatter={(v) => fmtMoney(String(v))} />
      </PieChart>
    </ResponsiveContainer>
  )
}

export function CompareChart({ points }: { points: { date: string; mf_value: string; fd_value: string }[] }) {
  const data = points.map((p) => ({ date: p.date, mf: Number(p.mf_value), fd: Number(p.fd_value), mfs: p.mf_value, fds: p.fd_value }))
  return (
    <ResponsiveContainer width="100%" height={260}>
      <LineChart data={data} margin={{ left: 4, right: 12, top: 8 }}>
        <CartesianGrid stroke="#e3e8f0" vertical={false} />
        <XAxis dataKey="date" tickFormatter={(d: string) => fmtDate(d).slice(3)} minTickGap={48} tick={{ fontSize: 12, fill: '#5b6678' }} axisLine={false} tickLine={false} />
        <YAxis tickFormatter={(v: number) => fmtCompact(String(Math.round(v)))} width={74} tick={{ fontSize: 12, fill: '#5b6678' }} axisLine={false} tickLine={false} />
        <Tooltip content={({ active, payload }) => active && payload?.length ? (
          <div className="rounded-lg border border-border bg-white p-3 text-xs shadow-lg">
            <div className="mb-1 font-semibold">{fmtDate(payload[0].payload.date)}</div>
            <div className="flex justify-between gap-6"><span className="text-primary">Mutual funds</span><span className="num font-semibold">{fmtMoney(payload[0].payload.mfs)}</span></div>
            <div className="flex justify-between gap-6"><span className="text-[#d9a406]">Fixed deposit</span><span className="num font-semibold">{fmtMoney(payload[0].payload.fds)}</span></div>
          </div>) : null} />
        <Legend verticalAlign="top" align="right" height={28} iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
        <Line isAnimationActive={false} type="monotone" dataKey="mf" name="Mutual funds" stroke="#0d6e66" strokeWidth={2.5} dot={false} />
        <Line isAnimationActive={false} type="monotone" dataKey="fd" name="Fixed deposit" stroke="#d9a406" strokeWidth={2.5} strokeDasharray="6 4" dot={false} />
      </LineChart>
    </ResponsiveContainer>
  )
}
