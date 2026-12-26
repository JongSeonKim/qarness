import { useBlocker } from '@tanstack/react-router'
import { useContext, useLayoutEffect, useRef } from 'react'

import { protectInput } from '@/api/accounts'
import { Button } from '@/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { returnFocus } from '@/ui/return-focus'

import { SessionCovered } from './unsent'

/** 저장하지 않은 입력이 있는 화면이다. 떠날 때 묻고, 로그인이 만료되면 입력을 지키게 한다. */
export function LeaveGuard({
  dirty,
  onBlock,
  onStay,
}: {
  dirty: boolean
  onBlock?: () => HTMLElement | (() => HTMLElement | null) | null
  onStay?: () => void
}) {
  const covered = useContext(SessionCovered)
  const previous = useRef<HTMLElement | (() => HTMLElement | null) | null>(null)
  const staying = useRef(false)
  useLayoutEffect(() => (dirty ? protectInput() : undefined), [dirty])
  const blocker = useBlocker({
    // 덮은 동안에는 이동을 취소한다. 확인 창을 열면 로그인까지 낭독기에서 숨겨진다.
    withResolver: !covered,
    disabled: !dirty,
    enableBeforeUnload: dirty,
    shouldBlockFn: ({ current, next }) => {
      if (current.pathname === next.pathname && JSON.stringify(current.search) === JSON.stringify(next.search))
        return false
      if (covered) return true
      const focused = document.activeElement
      previous.current = onBlock?.() ?? (focused instanceof HTMLElement && focused !== document.body ? focused : null)
      staying.current = false
      return true
    },
  })
  useLayoutEffect(() => {
    if (!covered || blocker?.status !== 'blocked') return
    // 덮기 전의 이동을 취소하고 시트의 닫기 잠금을 푼다. 초점은 로그인에 둔다.
    previous.current = null
    blocker.reset()
    onStay?.()
  }, [covered, blocker, onStay])
  if (covered || blocker?.status !== 'blocked') return null
  const reset = blocker.reset
  function stay() {
    staying.current = true
    reset()
    onStay?.()
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) stay()
      }}
    >
      <DialogContent
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          const target = previous.current
          if (staying.current) returnFocus(typeof target === 'function' ? target() : target)
          else if (target instanceof HTMLElement && target.isConnected) target.focus({ preventScroll: true })
        }}
      >
        <DialogHeader>
          <DialogTitle className="sr-only">저장하지 않은 편집</DialogTitle>
          <DialogDescription>이 화면을 떠나면 저장하지 않은 편집이 사라집니다.</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={stay}>
            머무르기
          </Button>
          <Button onClick={blocker.proceed}>떠나기</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
