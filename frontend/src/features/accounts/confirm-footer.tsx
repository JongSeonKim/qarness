import type { RefObject } from 'react'

import { Button } from '@/ui/button'
import { DialogClose, DialogFooter } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'

/** `label`이 없으면 더 보낼 수 없는 창이라 「닫기」만 둔다. */
export function ConfirmFooter({
  pending,
  pendingRef,
  label,
  destructive,
  disabled,
}: {
  pending: boolean
  pendingRef: RefObject<boolean>
  label?: string
  destructive?: boolean
  disabled?: boolean
}) {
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
          variant={destructive ? 'destructive' : 'default'}
          disabled={disabled}
          aria-disabled={pending}
          className={lockedButtonClass}
        >
          {label}
        </Button>
      )}
    </DialogFooter>
  )
}
