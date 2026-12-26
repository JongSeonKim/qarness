import type { ReactNode } from 'react'

export function PageHeader({ children }: { children: ReactNode }) {
  return <header className="flex min-h-8 items-center justify-between gap-4">{children}</header>
}
