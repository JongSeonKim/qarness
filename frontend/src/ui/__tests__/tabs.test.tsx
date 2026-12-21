import '@testing-library/jest-dom/vitest'

import { act, cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, expect, test, vi } from 'vitest'

import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/ui/tabs'

afterEach(cleanup)

function Sample() {
  const [value, setValue] = useState<'edit' | 'preview'>('edit')
  return (
    <Tabs value={value} onValueChange={(next) => setValue(next === 'preview' ? 'preview' : 'edit')}>
      <TabsList aria-label="본문 보기 방식">
        <TabsTrigger value="edit">편집</TabsTrigger>
        <TabsTrigger value="preview">미리 보기</TabsTrigger>
      </TabsList>
      <TabsContent value="edit">
        <textarea aria-label="본문" />
      </TabsContent>
      <TabsContent value="preview">
        <p>미리 본 내용</p>
      </TabsContent>
    </Tabs>
  )
}

function ControlledSample({ value }: { value: 'edit' | 'preview' }) {
  return (
    <Tabs value={value}>
      <TabsList aria-label="본문 보기 방식">
        <TabsTrigger value="edit">편집</TabsTrigger>
        <TabsTrigger value="preview">미리 보기</TabsTrigger>
      </TabsList>
      <TabsContent value="edit">
        <textarea aria-label="본문" />
      </TabsContent>
      <TabsContent value="preview">
        <p>미리 본 내용</p>
      </TabsContent>
    </Tabs>
  )
}

function TrackingSample({ onChange }: { onChange?: (value: string) => void }) {
  const [value, setValue] = useState<'edit' | 'preview'>('edit')
  return (
    <Tabs
      value={value}
      onValueChange={(next) => {
        onChange?.(next)
        setValue(next === 'preview' ? 'preview' : 'edit')
      }}
    >
      <TabsList aria-label="본문 보기 방식">
        <TabsTrigger value="edit">편집</TabsTrigger>
        <TabsTrigger value="preview">미리 보기</TabsTrigger>
      </TabsList>
      <TabsContent value="edit">
        <textarea aria-label="본문" />
      </TabsContent>
      <TabsContent value="preview">
        <p>미리 본 내용</p>
      </TabsContent>
    </Tabs>
  )
}

test('탭을 누르면 다른 탭은 한 번만, 이미 선택된 탭은 변경을 통지하지 않는다', async () => {
  const user = userEvent.setup()
  const onChange = vi.fn()
  render(<TrackingSample onChange={onChange} />)
  const edit = screen.getByRole('tab', { name: '편집' })
  const preview = screen.getByRole('tab', { name: '미리 보기' })
  expect(edit).toHaveAttribute('aria-selected', 'true')

  await user.click(preview)
  expect(onChange).toHaveBeenCalledTimes(1)
  expect(onChange).toHaveBeenLastCalledWith('preview')
  expect(preview).toHaveAttribute('aria-selected', 'true')

  await user.click(preview)
  expect(onChange).toHaveBeenCalledTimes(1)

  await user.click(edit)
  expect(onChange).toHaveBeenCalledTimes(2)
  expect(onChange).toHaveBeenLastCalledWith('edit')

  screen.getByRole('tabpanel', { name: '편집' }).focus()
  await user.click(edit)
  expect(onChange).toHaveBeenCalledTimes(2)
  expect(edit).toHaveFocus()
})

test('바깥에서 값을 바꿔 전환해도 선택된 탭이 키보드 이동 대상이 된다', async () => {
  const user = userEvent.setup()
  const { rerender } = render(<ControlledSample value="preview" />)
  const edit = screen.getByRole('tab', { name: '편집' })
  const preview = screen.getByRole('tab', { name: '미리 보기' })
  await user.click(preview)
  expect(preview).toHaveAttribute('tabindex', '0')

  rerender(<ControlledSample value="edit" />)
  expect(edit).toHaveAttribute('aria-selected', 'true')
  expect(edit).toHaveAttribute('tabindex', '0')
  expect(preview).toHaveAttribute('tabindex', '-1')

  screen.getByRole('tabpanel', { name: '편집' }).focus()
  await user.tab({ shift: true })
  expect(edit).toHaveFocus()
})

test('탭을 누르면 누른 탭에 초점을 두고 선택하며 Tab은 현재 패널로 간다', async () => {
  const user = userEvent.setup()
  render(<Sample />)

  const edit = screen.getByRole('tab', { name: '편집' })
  const preview = screen.getByRole('tab', { name: '미리 보기' })
  expect(edit).toHaveAttribute('aria-selected', 'true')
  expect(preview).toHaveAttribute('aria-selected', 'false')
  expect(preview).toHaveAttribute('tabindex', '-1')

  await user.click(preview)
  expect(preview).toHaveFocus()
  expect(preview).toHaveAttribute('aria-selected', 'true')
  expect(preview).toHaveAttribute('tabindex', '0')
  expect(edit).toHaveAttribute('aria-selected', 'false')
  expect(edit).toHaveAttribute('tabindex', '-1')
  expect(screen.getByRole('tabpanel', { name: '미리 보기' })).toBeVisible()
  expect(screen.queryByRole('tabpanel', { name: '편집' })).not.toBeInTheDocument()

  await user.tab()
  expect(screen.getByRole('tabpanel', { name: '미리 보기' })).toHaveFocus()

  await user.click(edit)
  expect(edit).toHaveFocus()
  await user.tab()
  expect(screen.getByRole('tabpanel', { name: '편집' })).toHaveFocus()
})

test('방향키와 Home·End로 옮기면 바로 선택하고 초점도 옮긴다', async () => {
  const user = userEvent.setup()
  render(<Sample />)
  const edit = screen.getByRole('tab', { name: '편집' })
  const preview = screen.getByRole('tab', { name: '미리 보기' })
  act(() => edit.focus())

  await user.keyboard('{ArrowRight}')
  expect(preview).toHaveFocus()
  expect(preview).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tabpanel', { name: '미리 보기' })).toBeVisible()

  await user.keyboard('{ArrowLeft}')
  expect(edit).toHaveFocus()
  expect(edit).toHaveAttribute('aria-selected', 'true')

  await user.keyboard('{End}')
  expect(preview).toHaveFocus()
  expect(preview).toHaveAttribute('aria-selected', 'true')

  await user.keyboard('{Home}')
  expect(edit).toHaveFocus()
  expect(edit).toHaveAttribute('aria-selected', 'true')
})
