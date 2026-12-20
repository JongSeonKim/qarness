import type { RefObject } from 'react'

import { Button } from '@/ui/button'
import { DialogClose, DialogFooter } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'

export function ConfirmFooter({
  pending,
  pendingRef,
  label,
}: {
  pending: boolean
  pendingRef: RefObject<boolean>
  label: string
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
          취소
        </Button>
      </DialogClose>
      <Button type="submit" aria-disabled={pending} className={lockedButtonClass}>
        {label}
      </Button>
    </DialogFooter>
  )
}
