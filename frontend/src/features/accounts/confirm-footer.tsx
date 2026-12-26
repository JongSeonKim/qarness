import type { RefObject } from 'react'

import { useServerConnection } from '@/domain/environment-context'
import { Button } from '@/ui/button'
import { DialogClose, DialogFooter } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'

export function ConfirmFooter({
  pending,
  pendingRef,
  label,
  destructive,
  disabled,
  offlineNoticeId,
}: {
  pending: boolean
  pendingRef: RefObject<boolean>
  label?: string
  destructive?: boolean
  disabled?: boolean
  offlineNoticeId: string
}) {
  const { offlineButton } = useServerConnection(offlineNoticeId)
  const variant = destructive ? 'destructive' : 'default'
  return (
    <DialogFooter>
      <DialogClose asChild>
        <Button
          variant="outline"
          type="button"
          aria-disabled={pending}
          className={lockedButtonClass}
          onClick={(event) => {
            if (pendingRef.current) event.preventDefault()
          }}
        >
          {label ? '취소' : '닫기'}
        </Button>
      </DialogClose>
      {label && (
        <Button
          type="submit"
          variant={variant}
          disabled={disabled}
          aria-disabled={pending}
          className={lockedButtonClass}
          {...(!pending && !disabled ? offlineButton(variant) : undefined)}
        >
          {label}
        </Button>
      )}
    </DialogFooter>
  )
}
