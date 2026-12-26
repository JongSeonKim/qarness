import { type MouseEvent, useCallback } from 'react'

import { Button } from '@/ui/button'
import { lockedButtonClass } from '@/ui/form'

export function RetryError({
  message,
  busy,
  onRetry,
  restoreFocusWithin,
}: {
  message: string
  busy?: boolean
  onRetry: (event: MouseEvent<HTMLButtonElement>) => void
  restoreFocusWithin?: string
}) {
  const button = useCallback(
    (node: HTMLButtonElement | null) => {
      if (!node || !restoreFocusWithin) return
      const region = node.closest<HTMLElement>(restoreFocusWithin)
      if (!region) return
      return () => {
        if (document.activeElement !== node) return
        // 같은 화면에서 버튼을 지운 뒤에 새 안내나 제목을 찾는다.
        queueMicrotask(() => {
          if (node.isConnected || !region.isConnected || document.activeElement !== document.body) return
          const target =
            region.querySelector<HTMLElement>('[role="alert"][tabindex="-1"]') ??
            region.querySelector<HTMLElement>('h1[tabindex="-1"]') ??
            region
          target.focus({ preventScroll: true })
        })
      }
    },
    [restoreFocusWithin],
  )
  return (
    <div className="flex flex-wrap items-center gap-3">
      <p role="alert" data-screen-message="">
        {message}
      </p>
      <Button
        ref={button}
        variant="outline"
        type="button"
        aria-disabled={busy}
        className={lockedButtonClass}
        onClick={onRetry}
      >
        다시 시도
      </Button>
    </div>
  )
}
