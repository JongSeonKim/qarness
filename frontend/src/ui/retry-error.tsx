import type { MouseEventHandler } from 'react'

import { Button } from '@/ui/button'
import { lockedButtonClass } from '@/ui/form'

export function RetryError({
  message,
  busy,
  onRetry,
}: {
  message: string
  busy: boolean
  onRetry: MouseEventHandler<HTMLButtonElement>
}) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <p role="alert">{message}</p>
      <Button variant="outline" type="button" aria-disabled={busy} className={lockedButtonClass} onClick={onRetry}>
        다시 시도
      </Button>
    </div>
  )
}
