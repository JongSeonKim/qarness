import { type ReactNode, useEffect, useLayoutEffect, useRef } from 'react'

import { Button } from '@/ui/button'

/**
 * 실행 값을 읽지 못한 안내다. 다시 읽기에 성공하면 사라지며,
 * 초점이 여기 있었으면 `onRecovered`가 옮길 곳을 정한다.
 */
export function RunReadFailure({
  children,
  onRetry,
  onRecovered,
}: {
  children: ReactNode
  onRetry: () => void
  onRecovered?: () => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const recovered = useRef(onRecovered)
  useEffect(() => {
    recovered.current = onRecovered
  })
  useLayoutEffect(() => {
    const node = box.current
    return () => {
      if (!node?.contains(document.activeElement)) return
      // 옮길 곳이 이번에 그려지는 것일 수 있어 그린 뒤에 옮긴다.
      queueMicrotask(() => {
        if (document.activeElement === document.body) recovered.current?.()
      })
    }
  }, [])
  return (
    <div ref={box} className="flex flex-wrap items-center gap-2">
      <p role="alert" className="text-sm leading-5">
        {children}
      </p>
      <Button
        variant="outline"
        size="sm"
        type="button"
        onClick={(event) => {
          if (event.detail > 1) return
          // 눌러도 버튼에 초점을 주지 않는 브라우저가 있다.
          event.currentTarget.focus()
          onRetry()
        }}
      >
        다시 시도
      </Button>
    </div>
  )
}
