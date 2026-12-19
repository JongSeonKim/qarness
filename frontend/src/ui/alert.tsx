import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from 'cn'
import * as React from 'react'

const alertVariants = cva('grid w-full gap-1 rounded-[10px] border px-[11px] py-[9px] text-sm leading-5 break-keep', {
  variants: {
    variant: {
      danger: 'border-danger-border bg-danger text-danger-foreground',
      warning: 'border-warning-border bg-warning text-warning-foreground',
    },
  },
  defaultVariants: {
    variant: 'danger',
  },
})

function Alert({ className, variant, ...props }: React.ComponentProps<'div'> & VariantProps<typeof alertVariants>) {
  return <div data-slot="alert" role="alert" className={cn(alertVariants({ variant }), className)} {...props} />
}

function AlertTitle({ className, ...props }: React.ComponentProps<'div'>) {
  return <div data-slot="alert-title" className={cn('font-medium text-inherit', className)} {...props} />
}

function AlertDescription({ className, ...props }: React.ComponentProps<'div'>) {
  return <div data-slot="alert-description" className={cn(className)} {...props} />
}

export { Alert, AlertDescription, AlertTitle }
