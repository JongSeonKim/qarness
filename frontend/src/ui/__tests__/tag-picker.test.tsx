import '@testing-library/jest-dom/vitest'

import { act, cleanup, render, screen } from '@testing-library/react'
import { createRef } from 'react'
import { afterEach, expect, test, vi } from 'vitest'

import { TagPicker } from '@/ui/tag-picker'

const mocks = vi.hoisted(() => ({ revealErrorInMain: vi.fn() }))

vi.mock('@/ui/main-scroll', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/ui/main-scroll')>()
  return { ...actual, revealErrorInMain: mocks.revealErrorInMain }
})

afterEach(() => {
  cleanup()
  mocks.revealErrorInMain.mockClear()
})

test('오류를 드러내는 요청은 한 번만 실행하고 뒤에 오류 문구가 바뀌어도 다시 실행하지 않는다', () => {
  const picker = createRef<{ showError: () => void }>()
  const props = {
    label: '분류 (선택)',
    placeholder: '분류 선택',
    options: [{ id: 'c1a7e9d2-4b8f-4f0a-9e2d-6a5b3c1d0001', label: '결제' }],
    tags: [],
    onToggle: vi.fn(),
    searchKey: (text: string) => text.trim().toLowerCase(),
    noMatch: '없음',
    locked: false,
  }
  const { rerender } = render(<TagPicker {...props} inputRef={picker} error="분류가 삭제됐습니다." />)

  act(() => picker.current?.showError())
  expect(screen.getByRole('combobox', { name: '분류 (선택)' })).toHaveFocus()
  expect(mocks.revealErrorInMain).toHaveBeenCalledTimes(1)
  expect(mocks.revealErrorInMain.mock.calls[0]?.[0]).toBeInstanceOf(HTMLInputElement)
  expect(mocks.revealErrorInMain.mock.calls[0]?.[1]).toHaveTextContent('분류가 삭제됐습니다.')

  rerender(<TagPicker {...props} inputRef={picker} error="다른 오류입니다." />)
  expect(mocks.revealErrorInMain).toHaveBeenCalledTimes(1)
})
