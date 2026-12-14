import type { ReactNode } from 'react'

import { Button } from './Button'

export function Loading() {
  return (
    <p role="status" className="text-muted">
      불러오는 중
    </p>
  )
}

export function LoadError({ retry }: { retry: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <p role="alert">불러오지 못했습니다.</p>
      <Button onClick={retry}>다시 시도</Button>
    </div>
  )
}

export function FormError({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="rounded-lg border border-tone-red-line bg-panel-red-bg px-3 py-2 text-tone-red-fg">
      {children}
    </p>
  )
}
