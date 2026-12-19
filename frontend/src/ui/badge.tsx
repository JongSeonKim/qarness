import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from 'cn'
import * as React from 'react'

const badgeVariants = cva(
  'inline-flex h-5 shrink-0 items-center rounded-full border px-2 text-xs leading-4 font-medium whitespace-nowrap',
  {
    variants: {
      variant: {
        danger: 'border-danger-border bg-danger text-danger-foreground',
        warning: 'border-warning-border bg-warning text-warning-foreground',
        neutral: 'border-neutral-border bg-neutral text-neutral-foreground',
        outline: 'border-neutral-border bg-background text-neutral-foreground',
      },
    },
    defaultVariants: {
      variant: 'neutral',
    },
  },
)

function Badge({ className, variant, ...props }: React.ComponentProps<'span'> & VariantProps<typeof badgeVariants>) {
  return <span data-slot="badge" className={cn(badgeVariants({ variant }), className)} {...props} />
}

export { Badge }
