import '@testing-library/jest-dom/vitest'

import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { toast } from 'sonner'
import { afterEach, expect, test, vi } from 'vitest'

import { Dialog, DialogContent, DialogTitle } from '@/ui/dialog'
import { Toaster } from '@/ui/sonner'

afterEach(() => {
  toast.dismiss()
  cleanup()
})

test('창이 열린 채 뜬 토스트의 동작을 눌러도 창이 닫히지 않는다', async () => {
  const input = userEvent.setup()
  const action = vi.fn()
  const change = vi.fn()
  render(
    <>
      <Dialog open onOpenChange={change}>
        <DialogContent aria-describedby={undefined}>
          <DialogTitle>창</DialogTitle>
        </DialogContent>
      </Dialog>
      <Toaster />
    </>,
  )
  toast('알림', { action: <button onClick={action}>동작</button> })

  await input.click(await screen.findByRole('button', { name: '동작' }))
  expect(action).toHaveBeenCalledOnce()
  expect(change).not.toHaveBeenCalled()
})

test('창이 열린 채 토스트를 닫아도 창이 남는다', async () => {
  const input = userEvent.setup()
  const change = vi.fn()
  render(
    <>
      <Dialog open onOpenChange={change}>
        <DialogContent aria-describedby={undefined}>
          <DialogTitle>창</DialogTitle>
        </DialogContent>
      </Dialog>
      <Toaster />
    </>,
  )
  toast('알림')

  const region = await screen.findByRole('region', { name: '알림', hidden: true })
  await input.click(await within(region).findByRole('button', { name: '닫기', hidden: true }))
  await waitFor(() => expect(screen.queryByText('알림')).not.toBeInTheDocument())
  expect(change).not.toHaveBeenCalled()
})

test('토스트에 들어오기 전 자리가 없어졌으면 닫은 뒤 화면 제목에 초점을 둔다', async () => {
  const input = userEvent.setup()
  render(
    <>
      <main>
        <h1>화면</h1>
        <button>앞 자리</button>
      </main>
      <Toaster />
    </>,
  )
  const before = screen.getByRole('button', { name: '앞 자리' })
  before.focus()
  toast('알림')
  const close = await screen.findByRole('button', { name: '닫기' })
  close.focus()
  before.remove()
  await input.keyboard('{Enter}')
  expect(screen.getByRole('heading', { name: '화면' })).toHaveFocus()
})
