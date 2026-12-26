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
        // 한글 조합 중 Esc는 조합을 취소한다. 확인 창이 열려 있을 때는 뒤의 시트까지 닫히면 안 된다.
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
  locked?: boolean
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
