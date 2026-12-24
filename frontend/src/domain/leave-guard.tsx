import { useBlocker } from '@tanstack/react-router'
import { useRef } from 'react'

import { Button } from '@/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'

export function LeaveGuard({ dirty, onStay }: { dirty: boolean; onStay?: () => void }) {
  const previous = useRef<HTMLElement | null>(null)
  const blocker = useBlocker({
    withResolver: true,
    disabled: !dirty,
    enableBeforeUnload: dirty,
    shouldBlockFn: ({ current, next }) =>
      current.pathname !== next.pathname || JSON.stringify(current.search) !== JSON.stringify(next.search),
  })
  if (blocker.status !== 'blocked') return null
  const reset = blocker.reset
  function stay() {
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
        onOpenAutoFocus={() => {
          previous.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          if (previous.current?.isConnected) previous.current.focus()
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
