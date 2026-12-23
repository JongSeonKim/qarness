import { cn } from 'cn'
import type { ReactNode } from 'react'

export function EntryCard({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return (
    <main className="bg-sidebar flex min-h-dvh justify-center p-6">
      <div
        className={cn(
          'border-border my-auto flex w-full flex-col gap-4 rounded-[14px] border bg-white p-[23px]',
          wide ? 'max-w-[480px]' : 'max-w-[400px]',
        )}
      >
        <p className="text-base leading-6 font-semibold">qarness</p>
        {children}
      </div>
    </main>
  )
}
