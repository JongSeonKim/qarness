import { cn } from 'cn'
import type { ComponentProps } from 'react'

export function SectionCard({ children, className, ...props }: ComponentProps<'section'>) {
  return (
    <section className={cn('bg-card flex min-w-0 flex-col gap-4 rounded-[14px] border p-[15px]', className)} {...props}>
      {children}
    </section>
  )
}
