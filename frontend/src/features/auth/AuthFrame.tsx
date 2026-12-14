import type { ReactNode } from 'react'

import { Card } from '@/ui/Card'

export function AuthFrame({
  title,
  description,
  children,
}: {
  title: string
  description?: string
  children: ReactNode
}) {
  return (
    <main className="grid min-h-dvh place-items-center p-6">
      <Card className="w-full max-w-[440px] p-8 shadow-sm" aria-labelledby="auth-title">
        <p className="font-semibold text-accent">qarness</p>
        <h1 className="mt-2 text-4xl font-bold text-ink" id="auth-title">
          {title}
        </h1>
        {description && <p className="mt-3 text-sub">{description}</p>}
        <div className="mt-6 flex flex-col gap-4">{children}</div>
      </Card>
    </main>
  )
}
