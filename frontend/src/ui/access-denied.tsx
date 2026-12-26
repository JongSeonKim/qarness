import { Inbox } from 'lucide-react'

export function AccessDenied({ focusable }: { focusable?: boolean }) {
  return (
    <div
      role="alert"
      tabIndex={focusable ? -1 : undefined}
      className="text-foreground flex h-48 flex-col items-center justify-center gap-2 text-center"
    >
      <span className="flex size-6 items-center justify-center">
        <Inbox aria-hidden="true" className="size-4" />
      </span>
      <p className="text-foreground text-base leading-6 font-semibold" data-screen-message="">
        접근 권한이 없습니다.
      </p>
      <p className="text-muted-foreground text-sm leading-5">접근이 필요하면 관리자에게 문의하세요.</p>
    </div>
  )
}
