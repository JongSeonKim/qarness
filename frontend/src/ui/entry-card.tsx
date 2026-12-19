import type { ReactNode } from 'react'

export function EntryCard({ children }: { children: ReactNode }) {
  return (
    <main className="bg-sidebar flex min-h-dvh justify-center p-6">
      <div className="border-border my-auto flex w-full max-w-[400px] flex-col gap-4 rounded-[14px] border bg-white p-[23px]">
        <p className="text-base leading-6 font-semibold">qarness</p>
        {children}
      </div>
    </main>
  )
}
