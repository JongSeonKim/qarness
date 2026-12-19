import { cn } from 'cn'
import type * as React from 'react'

export const accountCardClass =
  'border-border bg-card flex w-full min-w-0 flex-col gap-4 rounded-[14px] border p-[15px]'
export const cardTitleClass = 'text-base leading-6 font-semibold'

export function AccountCard({ className, ...props }: React.ComponentProps<'section'>) {
  return <section className={cn(accountCardClass, className)} {...props} />
}
