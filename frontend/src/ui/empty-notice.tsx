import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'

import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/ui/empty'

export function EmptyNotice({
  icon: Icon,
  title,
  description,
  role,
  titleClassName,
  bordered = true,
  focusable,
  action,
}: {
  icon: LucideIcon
  title?: string
  description?: string
  role?: 'alert' | 'status'
  titleClassName?: string
  bordered?: boolean
  focusable?: boolean
  action?: ReactNode
}) {
  const heading = (
    <>
      {title && <EmptyTitle className={titleClassName}>{title}</EmptyTitle>}
      {description && <EmptyDescription>{description}</EmptyDescription>}
    </>
  )
  return (
    <Empty className={bordered ? 'border border-solid' : 'border-0'}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon aria-hidden="true" />
        </EmptyMedia>
        {role ? (
          <div role={role} tabIndex={focusable ? -1 : undefined} className="flex flex-col items-center gap-4">
            {heading}
          </div>
        ) : (
          heading
        )}
      </EmptyHeader>
      {action && <EmptyContent>{action}</EmptyContent>}
    </Empty>
  )
}
