import { cn } from 'cn'
import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react'

import { connectionNoticeId, useEnvironment } from '@/domain/environment-context'
import { Alert } from '@/ui/alert'
import { ClockTime } from '@/ui/clock-time'
import { lockedButtonClass } from '@/ui/form'

// 열린 시트와 확인 창에 둔 안내의 수다. 하나라도 있으면 본문의 안내는 읽지 않는다.
let inWindows = 0
const watchers = new Set<() => void>()

function watch(notify: () => void) {
  watchers.add(notify)
  return () => {
    watchers.delete(notify)
  }
}

function count(step: number) {
  inWindows += step
  watchers.forEach((notify) => notify())
}

/**
 * 서버 연결 끊김 띠다. 상단 막대 아래에 두고, 열린 시트와 확인 창은 `id`를 달리해 안에도 둔다.
 */
export function ConnectionNotice({
  id = connectionNoticeId,
  silent = false,
  className,
}: {
  id?: string
  /** 위에 뜬 창의 안내가 대신 읽힌다. */
  silent?: boolean
  className?: string
}) {
  const { disconnected, reconnecting, lostAsOf, retry } = useEnvironment()
  /** 초점이 「다시 시도」에 있던 채 띠가 지워졌다. 창 안의 띠면 그 창을 담는다. */
  const leftFocus = useRef<{ dialog: HTMLElement | null } | null>(null)
  // 창을 연 뒤에 끼워지는 본문 띠에는 `aria-hidden`이 붙지 않아 읽히지 않게 따로 막는다.
  const inWindow = id !== connectionNoticeId
  const behind = useSyncExternalStore(watch, () => !inWindow && inWindows > 0)

  useEffect(() => {
    if (!inWindow) return
    count(1)
    return () => count(-1)
  }, [inWindow])

  // 버튼이 지워지는 순간 초점이 거기 있었는지만 본다. 다른 곳을 누른 뒤에는 옮기지 않는다.
  const button = useCallback((node: HTMLButtonElement | null) => {
    if (!node) return
    const dialog = node.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]')
    return () => {
      leftFocus.current = document.activeElement === node ? { dialog } : null
    }
  }, [])

  // 띠가 사라질 때 「다시 시도」에 있던 초점은 본문으로 옮긴다. 창 안의 띠였으면 창에 둔다.
  useEffect(() => {
    const left = leftFocus.current
    if (disconnected || !left) return
    leftFocus.current = null
    if (left.dialog?.isConnected) {
      if (!left.dialog.contains(document.activeElement)) left.dialog.focus()
      return
    }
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
      role={silent || behind ? undefined : 'status'}
      className={cn('mx-4 mt-3 flex w-auto shrink-0 flex-wrap items-center justify-between gap-x-4', className)}
    >
      <p id={id} tabIndex={-1} className="font-semibold">
        {reconnecting ? (
          '서버에 다시 연결 중'
        ) : (
          <>
            서버 연결 끊김
            {lostAsOf > 0 && (
              <>
                {' · '}
                <ClockTime value={new Date(lostAsOf).toISOString()} /> 기준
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
