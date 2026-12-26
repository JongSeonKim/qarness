import { cn } from 'cn'
import { useCallback, useEffect, useLayoutEffect, useRef, useSyncExternalStore } from 'react'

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
  const origin = useRef<HTMLElement | null>(null)
  const leftFocus = useRef<{ dialog: HTMLElement | null; origin: HTMLElement | null } | null>(null)
  // 창을 연 뒤에 끼워지는 본문 띠에는 `aria-hidden`이 붙지 않아 읽히지 않게 따로 막는다.
  const inWindow = id !== connectionNoticeId
  const behind = useSyncExternalStore(watch, () => !inWindow && inWindows > 0)

  useEffect(() => {
    if (!inWindow) return
    count(1)
    return () => count(-1)
  }, [inWindow])

  const notice = useCallback(
    (node: HTMLDivElement | null) => {
      if (!node) return
      const dialog = node.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]')
      return () => {
        const active = document.activeElement
        leftFocus.current = node.contains(active) ? { dialog, origin: active?.id === id ? origin.current : null } : null
        origin.current = null
      }
    },
    [id],
  )

  // 안내로 옮기기 전 초점을 돌려준다. 돌아갈 곳이 없으면 「다시 시도」와 같은 자리로 보낸다.
  useLayoutEffect(() => {
    const left = leftFocus.current
    if (disconnected || !left) return
    leftFocus.current = null
    if (document.activeElement !== document.body) return
    if (left.origin?.isConnected && (!left.dialog || left.dialog.contains(left.origin))) {
      left.origin.focus({ preventScroll: true })
      if (document.activeElement === left.origin) return
    }
    if (left.dialog?.isConnected) {
      left.dialog.focus({ preventScroll: true })
      return
    }
    const target = document.querySelector<HTMLElement>('main h1') ?? document.querySelector<HTMLElement>('main')
    if (!target) return
    // 다시 읽는 화면의 초점 처리에 끼어들지 않게 초점을 잃으면 되돌린다.
    if (!target.hasAttribute('tabindex')) {
      target.tabIndex = -1
      target.addEventListener('blur', () => target.removeAttribute('tabindex'), { once: true })
    }
    target.focus({ preventScroll: true })
  }, [disconnected])

  if (!disconnected) return null
  return (
    <Alert
      ref={notice}
      variant="warning"
      role={silent || behind ? undefined : 'status'}
      className={cn('mx-4 mt-3 flex w-auto shrink-0 flex-wrap items-center justify-between gap-x-4', className)}
    >
      <p
        id={id}
        tabIndex={-1}
        className="font-semibold"
        onFocus={({ relatedTarget }) => {
          if (relatedTarget instanceof HTMLElement) origin.current = relatedTarget
        }}
      >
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
