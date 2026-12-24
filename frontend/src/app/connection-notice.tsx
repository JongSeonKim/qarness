import { useEffect, useRef } from 'react'

import { clockLabel } from '@/domain/environment'
import { connectionNoticeId, useEnvironment } from '@/domain/environment-context'
import { Alert } from '@/ui/alert'
import { formatDateTime } from '@/ui/date-time'
import { lockedButtonClass } from '@/ui/form'

/** 상단 막대 아래의 서버 연결 끊김 띠다. */
export function ConnectionNotice() {
  const { disconnected, reconnecting, asOf, retry } = useEnvironment()
  const button = useRef<HTMLButtonElement>(null)
  const focused = useRef(false)

  // 띠가 사라질 때 「다시 시도」에 있던 초점은 본문으로 옮긴다.
  useEffect(() => {
    if (disconnected || !focused.current) return
    focused.current = false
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
      className="mx-4 mt-3 flex w-auto shrink-0 flex-wrap items-center justify-between gap-x-4"
    >
      <p id={connectionNoticeId} className="font-semibold">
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
        onFocus={() => {
          focused.current = true
        }}
        onBlur={(event) => {
          // 띠가 지워지며 생기는 blur에는 옮겨 간 곳이 없다.
          if (event.relatedTarget) focused.current = false
        }}
        onClick={() => {
          if (!reconnecting) retry()
        }}
      >
        다시 시도
      </button>
    </Alert>
  )
}
