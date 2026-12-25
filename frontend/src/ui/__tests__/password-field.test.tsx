import '@testing-library/jest-dom/vitest'

import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test } from 'vitest'

import { PasswordField } from '@/ui/password-field'

afterEach(cleanup)

function show(onSubmit: (type: string) => void = () => undefined) {
  const view = render(
    <form
      onSubmit={(event) => {
        event.preventDefault()
        onSubmit(screen.getByLabelText<HTMLInputElement>('새 암호').type)
      }}
    >
      <PasswordField label="새 암호" name="new" />
      <PasswordField label="새 암호 확인" name="confirm" />
      <button>저장</button>
      <button type="reset">초기화</button>
    </form>,
  )
  return { ...view, input: userEvent.setup() }
}

test('보기 버튼은 누른 칸만 보이고 다시 누르면 가리며 폼을 보내지 않는다', async () => {
  const sent: string[] = []
  const { input } = show((type) => sent.push(type))
  const field = screen.getByLabelText('새 암호')
  const other = screen.getByLabelText('새 암호 확인')
  await input.type(field, 'abcd1234')

  await input.click(screen.getByRole('button', { name: '새 암호 보기' }))
  expect(field).toHaveAttribute('type', 'text')
  expect(field).toHaveValue('abcd1234')
  expect(other).toHaveAttribute('type', 'password')
  const hide = screen.getByRole('button', { name: '새 암호 숨기기' })
  expect(hide).toHaveFocus()

  await input.click(hide)
  expect(field).toHaveAttribute('type', 'password')
  expect(screen.getByRole('button', { name: '새 암호 보기' })).toBeVisible()
  expect(sent).toEqual([])
})

test.each(['버튼', 'Enter'])('%s로 보내면 보내는 처리 전에 모든 칸을 가린다', async (way) => {
  const sent: string[] = []
  const { input } = show((type) => sent.push(type))
  await input.click(screen.getByRole('button', { name: '새 암호 보기' }))
  await input.click(screen.getByRole('button', { name: '새 암호 확인 보기' }))

  if (way === 'Enter') await input.type(screen.getByLabelText('새 암호 확인'), '{Enter}')
  else await input.click(screen.getByRole('button', { name: '저장' }))

  expect(sent).toEqual(['password'])
  expect(screen.getByLabelText('새 암호 확인')).toHaveAttribute('type', 'password')
})

test('폼을 초기화하면 다시 가린다', async () => {
  const { input } = show()
  await input.click(screen.getByRole('button', { name: '새 암호 보기' }))
  await input.click(screen.getByRole('button', { name: '초기화' }))
  expect(screen.getByLabelText('새 암호')).toHaveAttribute('type', 'password')
})

test.each(['readOnly', 'disabled'] as const)('입력칸이 %s면 보기 버튼은 잠기고 초점을 잃지 않는다', async (lock) => {
  const { rerender } = render(<PasswordField label="새 암호" />)
  const button = screen.getByRole('button', { name: '새 암호 보기' })
  button.focus()

  rerender(<PasswordField label="새 암호" {...{ [lock]: true }} />)
  await userEvent.click(button)

  expect(button).toHaveAttribute('aria-disabled', 'true')
  expect(button).toHaveFocus()
  expect(screen.getByLabelText('새 암호')).toHaveAttribute('type', 'password')
})

test.each(['readOnly', 'disabled'] as const)('보이는 칸이 %s로 잠기면 가리고 풀려도 가려 둔다', async (lock) => {
  const { rerender } = render(<PasswordField label="새 암호" />)
  await userEvent.click(screen.getByRole('button', { name: '새 암호 보기' }))

  rerender(<PasswordField label="새 암호" {...{ [lock]: true }} />)
  expect(screen.getByLabelText('새 암호')).toHaveAttribute('type', 'password')

  rerender(<PasswordField label="새 암호" />)
  expect(screen.getByLabelText('새 암호')).toHaveAttribute('type', 'password')
  expect(screen.getByRole('button', { name: '새 암호 보기' })).toBeVisible()
})

test('페이지를 떠날 때 가린다', async () => {
  const { input } = show()
  await input.click(screen.getByRole('button', { name: '새 암호 보기' }))
  fireEvent(window, new Event('pagehide'))
  expect(screen.getByLabelText('새 암호')).toHaveAttribute('type', 'password')
})
