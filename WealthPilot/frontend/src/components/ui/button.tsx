import { cva, type VariantProps } from 'class-variance-authority'
import { Loader2 } from 'lucide-react'
import type { ButtonHTMLAttributes, ReactNode } from 'react'
import { cn } from '@/lib/utils'

const button = cva(
  'inline-flex items-center justify-center gap-2 rounded-lg font-semibold whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-50 active:translate-y-px',
  {
    variants: {
      variant: {
        primary: 'bg-primary text-primary-foreground shadow-sm hover:bg-primary-hover',
        secondary: 'border border-border-strong bg-white text-foreground shadow-sm hover:bg-slate-50',
        danger: 'border border-danger/40 bg-white text-danger shadow-sm hover:bg-danger-soft',
        ghost: 'text-primary hover:bg-primary-soft',
      },
      size: { sm: 'h-8 px-3 text-[13px]', md: 'h-10 px-4 text-sm' },
    },
    defaultVariants: { variant: 'secondary', size: 'md' },
  },
)

interface Props extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof button> {
  loading?: boolean
  icon?: ReactNode
}

export function Button({ className, variant, size, loading, icon, children, disabled, ...rest }: Props) {
  return (
    <button className={cn(button({ variant, size }), className)} disabled={disabled || loading} {...rest}>
      {loading ? <Loader2 className="size-4 animate-spin" /> : icon}
      {children}
    </button>
  )
}
