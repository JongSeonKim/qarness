// 프로바이더 상세와 프로필 편집이 함께 쓰는 오른쪽 시트다.
import { type LucideIcon, XIcon } from 'lucide-react'
import { type ReactNode, useRef } from 'react'

import { ConnectionNotice } from '@/domain/connection-notice'
import { Button } from '@/ui/button'
import { lockedButtonClass } from '@/ui/form'
import { Sheet, SheetContent, SheetTitle } from '@/ui/sheet'

import { sheetNoticeId } from './sheet-route'

export function SettingsSheet({
  open,
  onClose,
  returnFocusId,
  fallbackFocusId,
  children,
}: {
  open: boolean
  onClose: () => void
  /** 닫은 뒤 초점을 둘 연 항목이다. 없어졌으면 `fallbackFocusId`에 둔다. */
  returnFocusId: string
  fallbackFocusId: string
  children: ReactNode
}) {
  const content = useRef<HTMLDivElement>(null)
  return (
    <Sheet open={open} onOpenChange={(next) => !next && onClose()}>
      <SheetContent
        ref={content}
        aria-describedby={undefined}
        className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-[640px] min-[641px]:data-[side=right]:sm:max-w-[512px]"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          content.current?.querySelector<HTMLElement>('[data-sheet-title]')?.focus()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          const target = document.getElementById(returnFocusId) ?? document.getElementById(fallbackFocusId)
          target?.focus()
        }}
        // Esc는 맨 위 창 하나만 닫는다. 확인 창이 위에 있으면 시트는 그대로 둔다.
        // 한글을 조합하는 중의 Esc는 조합을 거두는 키다.
        onEscapeKeyDown={(event) => {
          if (event.isComposing || document.querySelector('[data-slot="dialog-content"][data-state="open"]'))
            event.preventDefault()
        }}
      >
        {children}
      </SheetContent>
    </Sheet>
  )
}

export function SheetHead({
  icon: Icon,
  title,
  locked = false,
  covered = false,
  onClose,
}: {
  icon: LucideIcon
  title: string
  /** 저장 중이라 닫지 않는다. */
  locked?: boolean
  /** 위에 확인 창이 있다. 끊김은 그 창의 안내만 읽힌다. */
  covered?: boolean
  onClose: () => void
}) {
  return (
    <>
      <header className="flex shrink-0 items-center justify-between gap-2 p-[15px]">
        <div className="flex min-w-0 items-center gap-2">
          <Icon aria-hidden="true" className="size-[18px] shrink-0" />
          <SheetTitle
            data-sheet-title
            tabIndex={-1}
            className="min-w-0 text-base leading-6 font-semibold [overflow-wrap:anywhere] focus:not-focus-visible:outline-none"
          >
            {title}
          </SheetTitle>
        </div>
        <Button
          variant="ghost"
          size="icon-sm"
          type="button"
          aria-label="닫기"
          aria-disabled={locked}
          className={lockedButtonClass}
          onClick={onClose}
        >
          <XIcon aria-hidden="true" />
        </Button>
      </header>
      <ConnectionNotice id={sheetNoticeId} silent={covered} className="mx-[19px] mt-0 mb-2" />
    </>
  )
}

export function SheetBody({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto overscroll-contain px-[19px] py-[15px]">
      {children}
    </div>
  )
}

export function SheetFooter({ children }: { children: ReactNode }) {
  return <footer className="flex shrink-0 justify-end gap-2 p-[15px]">{children}</footer>
}
