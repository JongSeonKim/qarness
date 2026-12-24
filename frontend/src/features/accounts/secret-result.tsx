import { X } from 'lucide-react'
import type { ReactNode } from 'react'

import { Button } from '@/ui/button'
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
  const { copy, copyStatus } = state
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
          autoFocus
          className="self-start"
          onClick={() => void copy(value, copiedMessage, copyErrorMessage)}
        >
          {copyLabel}
        </Button>
        <p role="status" className={copyStatus ? undefined : 'sr-only'}>
          {copyStatus}
        </p>
        {afterCopy}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button">닫기</Button>
        </DialogClose>
      </DialogFooter>
    </>
  )
}
