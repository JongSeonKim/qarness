import * as RadixDialog from '@radix-ui/react-dialog'
import type { ReactElement, ReactNode } from 'react'

import { Button } from './Button'

export function Dialog({
  trigger,
  title,
  description,
  children,
}: {
  trigger: ReactElement
  title: string
  description: string
  children: ReactNode
}) {
  return (
    <RadixDialog.Root>
      <RadixDialog.Trigger asChild>{trigger}</RadixDialog.Trigger>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="fixed inset-0 z-10 bg-ink/40" />
        <RadixDialog.Content className="fixed top-1/2 left-1/2 z-20 w-[calc(100%-32px)] max-w-[440px] -translate-1/2 rounded-xl border border-line bg-white p-6 shadow-lg">
          <RadixDialog.Title className="text-2xl font-bold text-ink">{title}</RadixDialog.Title>
          <RadixDialog.Description className="mt-2 text-sub">{description}</RadixDialog.Description>
          <div className="mt-6 flex flex-wrap items-center justify-end gap-2">
            {children}
            <RadixDialog.Close asChild>
              <Button>닫기</Button>
            </RadixDialog.Close>
          </div>
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  )
}
