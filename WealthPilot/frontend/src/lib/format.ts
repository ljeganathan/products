/** Money/units arrive as decimal STRINGS. Format by string manipulation: never parseFloat money. */
export function groupIndian(intPart: string): string {
  const neg = intPart.startsWith('-')
  const digits = neg ? intPart.slice(1) : intPart
  if (digits.length <= 3) return intPart
  const last3 = digits.slice(-3)
  const rest = digits.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',')
  return `${neg ? '-' : ''}${rest},${last3}`
}

export function fmtDecimal(value: string | null | undefined, dp = 2): string {
  if (value == null || value === '') return '—'
  const [i, f = ''] = value.split('.')
  const frac = (f + '0'.repeat(dp)).slice(0, dp)
  return dp > 0 ? `${groupIndian(i)}.${frac}` : groupIndian(i)
}

export const fmtMoney = (v: string | null | undefined) => (v == null ? '—' : `₹${fmtDecimal(v, 2)}`)
export const fmtUnits = (v: string | null | undefined) => fmtDecimal(v, 3)

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const [y, m, d] = iso.slice(0, 10).split('-')
  const mon = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][Number(m) - 1]
  return `${d}-${mon}-${y}`
}

const isNeg = (v: string | null | undefined) => !!v && v.trim().startsWith('-')
export const signTone = (v: string | null | undefined): 'ok' | 'bad' | undefined => (v == null ? undefined : isNeg(v) ? 'bad' : Number(v) === 0 ? undefined : 'ok')

/** ₹ 54.11 L / ₹ 1.20 Cr for headline numbers; exact BigInt maths on the string, no float rounding of money. */
export function fmtCompact(v: string | null | undefined): string {
  if (v == null || v === '') return '—'
  const neg = isNeg(v)
  const [i] = v.replace('-', '').split('.')
  const n = BigInt(i)
  const unit = (div: bigint, suffix: string) => {
    const hundredths = (n * 100n) / div
    return `₹${neg ? '-' : ''}${hundredths / 100n}.${String(hundredths % 100n).padStart(2, '0')} ${suffix}`
  }
  if (n >= 10000000n) return unit(10000000n, 'Cr')
  if (n >= 100000n) return unit(100000n, 'L')
  return `₹${neg ? '-' : ''}${groupIndian(i)}`
}

export const fmtPct = (v: string | null | undefined) => (v == null ? '—' : `${isNeg(v) ? '' : '+'}${v}%`)
