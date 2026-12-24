import { cn } from 'cn'
import { useCallback, useEffect, useRef } from 'react'

import { clockLabel } from '@/domain/environment'
import { connectionNoticeId, useEnvironment } from '@/domain/environment-context'
import { Alert } from '@/ui/alert'
import { formatDateTime } from '@/ui/date-time'
import { lockedButtonClass } from '@/ui/form'

/**
 * 서버 연결 끊김 띠다. 상단 막대 아래에 두고, 열린 시트와 확인 창은 `id`를 달리해 안에도 둔다.
 */
export function ConnectionNotice({ id = connectionNoticeId, className }: { id?: string; className?: string }) {
  const { disconnected, reconnecting, asOf, retry } = useEnvironment()
  const leftFocus = useRef(false)

  // 버튼이 지워지는 순간 초점이 거기 있었는지만 본다. 다른 곳을 누른 뒤에는 옮기지 않는다.
  const button = useCallback((node: HTMLButtonElement | null) => {
    if (!node) return
    return () => {
      leftFocus.current = document.activeElement === node
    }
  }, [])

  // 띠가 사라질 때 「다시 시도」에 있던 초점은 본문으로 옮긴다.
  useEffect(() => {
    if (disconnected || !leftFocus.current) return
    leftFocus.current = false
    if (document.activeElement !== document.body) return
    const target = document.querySelector<HTMLElement>('main h1') ?? document.querySelector<HTMLElement>('main')
    if (!target) return
    // 다시 읽는 화면의 초점 처리에 끼어들지 않게 초점을 잃으면 되돌린다.
    target.tabIndex = -1
    target.addEventListener('blur', () => target.removeAttribute('tabindex'), { once: true })
    target.focus()
  }, [disconnected])

  if (!disconnected) return null
  return (
    <Alert
      variant="warning"
      role="status"
      className={cn('mx-4 mt-3 flex w-auto shrink-0 flex-wrap items-center justify-between gap-x-4', className)}
    >
      <p id={id} tabIndex={-1} className="font-semibold">
        {reconnecting ? (
          '서버에 다시 연결 중'
        ) : (
          <>
            서버 연결 끊김
            {asOf > 0 && (
              <>
                {' · '}
                <time
                  dateTime={new Date(asOf).toISOString()}
                  title={formatDateTime(new Date(asOf).toISOString())}
                  aria-label={formatDateTime(new Date(asOf).toISOString())}
                >
                  {clockLabel(asOf)}
                </time>{' '}
                기준
              </>
            )}
          </>
        )}
      </p>
      <button
        ref={button}
        type="button"
        aria-disabled={reconnecting}
        className={`cursor-pointer underline underline-offset-4 ${lockedButtonClass}`}
        onClick={() => {
          if (!reconnecting) retry()
        }}
      >
        다시 시도
      </button>
    </Alert>
  )
}
