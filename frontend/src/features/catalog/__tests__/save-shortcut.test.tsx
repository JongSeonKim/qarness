import '@testing-library/jest-dom/vitest'

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { createPortal } from 'react-dom'
import { afterEach, expect, test, vi } from 'vitest'

import { useSaveShortcut } from '@/features/catalog/save-shortcut'

afterEach(cleanup)

function Form({ blocked = false, onSubmit }: { blocked?: boolean; onSubmit: () => void }) {
  const handleSaveShortcut = useSaveShortcut(blocked)
  return (
    <form
      onKeyDown={handleSaveShortcut}
      onSubmit={(event) => {
        event.preventDefault()
        onSubmit()
      }}
    >
      <textarea aria-label="폼 안" />
      {createPortal(<textarea aria-label="포털 안" />, document.body)}
    </form>
  )
}

test('포털로 띄운 창의 글자 입력칸에서 누른 저장 단축키는 폼을 제출하지 않는다', () => {
  const onSubmit = vi.fn()
  render(<Form onSubmit={onSubmit} />)
  fireEvent.keyDown(screen.getByLabelText('포털 안'), { key: 'Enter', ctrlKey: true })
  expect(onSubmit).not.toHaveBeenCalled()
  fireEvent.keyDown(screen.getByLabelText('폼 안'), { key: 'Enter', ctrlKey: true })
  expect(onSubmit).toHaveBeenCalledOnce()
})

test.each([
  { change: '저장할 수 있는 채로 있으면 한 번 제출한다', states: [], submits: 1 },
  { change: '저장할 수 없게 되었다가 돌아오면 제출하지 않는다', states: [true, false], submits: 0 },
])('조합 중에 누른 저장 단축키는 $change', async ({ states, submits }) => {
  const onSubmit = vi.fn()
  const view = render(<Form onSubmit={onSubmit} />)
  const field = screen.getByLabelText('폼 안')
  act(() => field.focus())
  fireEvent.keyDown(field, { key: 'Enter', ctrlKey: true, isComposing: true })
  for (const blocked of states) view.rerender(<Form blocked={blocked} onSubmit={onSubmit} />)
  fireEvent.compositionEnd(field)
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(onSubmit).toHaveBeenCalledTimes(submits)
})
