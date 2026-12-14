import type { ComponentProps } from 'react'

const kinds = {
  primary: 'border-accent bg-accent text-white enabled:hover:bg-accent-hover',
  secondary: 'border-line2 bg-white text-ink enabled:hover:bg-bg',
}

export function Button({
  kind = 'secondary',
  type = 'button',
  className = '',
  ...props
}: ComponentProps<'button'> & { kind?: keyof typeof kinds }) {
  return (
    <button
      {...props}
      type={type}
      className={`inline-flex min-h-8 cursor-pointer items-center justify-center rounded-md border px-3 text-sm font-semibold disabled:cursor-not-allowed disabled:border-line disabled:bg-side disabled:text-muted ${kinds[kind]} ${className}`}
    />
  )
}
