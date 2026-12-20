import { X } from 'lucide-react'
import type { ReactNode } from 'react'

import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { DialogBody, DialogClose, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'

import type { useSecretResult } from './use-secret-result'

export function SecretResult({
  state,
  title,
  description,
  value,
  copyLabel,
  copiedMessage,
  copyErrorMessage,
  afterCopy,
  children,
}: {
  state: ReturnType<typeof useSecretResult>['result']
  title: string
  description: string
  value: string
  copyLabel: string
  copiedMessage: string
  copyErrorMessage: string
  afterCopy?: ReactNode
  children: ReactNode
}) {
  const { acknowledged, acknowledgement, acknowledgementId, onCheckedChange, copy, copyStatus, closeHint } = state
  return (
    <>
      <DialogHeader>
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription>{description}</DialogDescription>
      </DialogHeader>
      <DialogClose asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label="결과 창 닫기"
          className="absolute top-3.5 right-2"
        >
          <X aria-hidden="true" />
        </Button>
      </DialogClose>
      <DialogBody>
        {children}
        <Button
          variant="outline"
          type="button"
          className="self-start"
          onClick={() => void copy(value, copiedMessage, copyErrorMessage)}
        >
          {copyLabel}
        </Button>
        <p role="status" className={copyStatus ? undefined : 'sr-only'}>
          {copyStatus}
        </p>
        {afterCopy}
        <div className="flex items-center gap-2">
          <Checkbox
            ref={acknowledgement}
            id={acknowledgementId}
            checked={acknowledged}
            onCheckedChange={onCheckedChange}
          />
          <label htmlFor={acknowledgementId} className="cursor-pointer text-sm leading-5 font-normal">
            복사했거나 전달했습니다
          </label>
        </div>
        <p role="status" className={closeHint ? undefined : 'sr-only'}>
          {closeHint}
        </p>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" disabled={!acknowledged}>
            닫기
          </Button>
        </DialogClose>
      </DialogFooter>
    </>
  )
}
