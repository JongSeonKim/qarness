import { cn } from 'cn'
import { Inbox } from 'lucide-react'

export function AccessDenied({ focusable, adminOnly = false }: { focusable?: boolean; adminOnly?: boolean }) {
  return (
    <div
      role="alert"
      tabIndex={focusable ? -1 : undefined}
      className={cn(
        'text-foreground flex flex-col items-center justify-center gap-2 text-center',
        adminOnly ? 'min-h-48 flex-1' : 'h-48',
      )}
    >
      <span className="flex size-6 items-center justify-center">
        <Inbox aria-hidden="true" className="size-4" />
      </span>
      <p className="text-foreground text-base leading-6 font-semibold">
        {adminOnly ? '관리자 권한이 필요합니다.' : '접근 권한이 없습니다.'}
      </p>
      {!adminOnly && <p className="text-muted-foreground text-sm leading-5">접근이 필요하면 관리자에게 문의하세요.</p>}
    </div>
  )
}
