import type { ComponentProps } from 'react'

export function Badge({ className = '', ...props }: ComponentProps<'span'>) {
  return (
    <span
      {...props}
      className={`inline-flex h-7 items-center gap-2 rounded-md border border-tone-gray-line bg-tone-gray-bg px-2.5 text-sm font-semibold text-tone-gray-fg ${className}`}
    />
  )
}
