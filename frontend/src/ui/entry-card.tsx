import type { ReactNode } from 'react'

export function EntryCard({ children }: { children: ReactNode }) {
  return (
    <main className="bg-sidebar flex min-h-dvh justify-center p-6">
      <div className="my-auto flex w-full max-w-[400px] flex-col gap-4 rounded-[14px] bg-white p-6 shadow-[inset_0_0_0_1px_#e4e4e7]">
        <p className="text-base leading-6 font-semibold">qarness</p>
        {children}
      </div>
    </main>
  )
}
