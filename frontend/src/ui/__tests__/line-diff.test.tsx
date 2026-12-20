import '@testing-library/jest-dom/vitest'

import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'

import { LineDiff } from '@/ui/line-diff'

afterEach(cleanup)

test('두 글을 변경 전과 변경 후 상자로 나눠 바뀐 줄과 같은 줄을 보여 준다', () => {
  render(
    <LineDiff
      title="사용법"
      before={'1. 주문 키를 확인한다.\n2. 주문 응답을 읽는다.'}
      after={'1. 주문 키를 확인한다.\n2. 재고 응답을 읽는다.'}
    />,
  )

  expect(screen.getByRole('heading', { name: '사용법', level: 3 })).toBeVisible()
  const beforeBox = screen.getByRole('heading', { name: '변경 전', level: 4 }).closest('section')
  const afterBox = screen.getByRole('heading', { name: '변경 후', level: 4 }).closest('section')
  expect(beforeBox).not.toBeNull()
  expect(afterBox).not.toBeNull()

  expect(
    within(beforeBox!)
      .getByText(/1\. 주문 키를 확인한다\./)
      .closest('del'),
  ).toBeNull()
  expect(
    within(beforeBox!)
      .getByText(/2\. 주문 응답을 읽는다\./)
      .closest('del'),
  ).toBeVisible()
  expect(within(beforeBox!).queryByText(/2\. 재고 응답을 읽는다\./)).not.toBeInTheDocument()

  expect(
    within(afterBox!)
      .getByText(/1\. 주문 키를 확인한다\./)
      .closest('ins'),
  ).toBeNull()
  expect(
    within(afterBox!)
      .getByText(/2\. 재고 응답을 읽는다\./)
      .closest('ins'),
  ).toBeVisible()
  expect(within(afterBox!).queryByText(/2\. 주문 응답을 읽는다\./)).not.toBeInTheDocument()

  expect(screen.getByText('−')).toHaveAttribute('aria-hidden', 'true')
  expect(screen.getByText('+')).toHaveAttribute('aria-hidden', 'true')
})

test('바뀐 빈 줄은 (빈 줄)로 보인다', () => {
  render(<LineDiff title="개요" before={'첫 줄\n\n셋째 줄'} after={'첫 줄\n셋째 줄'} />)

  const removed = screen.getByText('(빈 줄)')
  expect(removed.closest('del')).toBeVisible()
  expect(removed.closest('del')?.closest('section')).toHaveTextContent('변경 전')
})

test('원문을 Markdown이나 HTML로 그리지 않고 글자 그대로 보여 준다', () => {
  const { container } = render(
    <LineDiff
      title="개요"
      before={'**굵게** <script>alert("전")</script>'}
      after={'  들여쓰기  두 칸\n<script>alert("후")</script>'}
    />,
  )

  expect(container.querySelector('script')).toBeNull()
  expect(screen.getByText('**굵게** <script>alert("전")</script>')).toBeVisible()
  expect(screen.getByText('<script>alert("후")</script>')).toBeVisible()
  expect(screen.getByText(/들여쓰기/).textContent).toBe('  들여쓰기  두 칸')
})

test.each([
  ['끝 줄바꿈 유무', '같은 줄', '같은 줄\n'],
  ['CRLF와 LF', '같은 줄\r\n', '같은 줄\n'],
])('%s만 달라도 바뀐 줄로 보여 준다', (_, before, after) => {
  render(<LineDiff title="용도" before={before} after={after} />)

  const removed = screen.getAllByText('같은 줄').find((node) => node.closest('del'))
  const added = screen.getAllByText('같은 줄').find((node) => node.closest('ins'))
  expect(removed).toBeVisible()
  expect(added).toBeVisible()
})

test('서로 완전히 다른 60,000자 두 글도 계산 한도 안에서 전체를 지운 줄과 더한 줄로 보여 준다', () => {
  const line = (prefix: string, index: number) => `${prefix}${String(index).padStart(36, '0')}`
  const before = `${Array.from({ length: 1500 }, (_, index) => line('old', index)).join('\n')}\n`
  const after = `${Array.from({ length: 1500 }, (_, index) => line('new', index)).join('\n')}\n`
  expect(before.length).toBe(60000)
  expect(after.length).toBe(60000)

  const { container } = render(<LineDiff title="사용법" before={before} after={after} />)

  expect(container.querySelectorAll('del')).toHaveLength(1500)
  expect(container.querySelectorAll('ins')).toHaveLength(1500)
  expect(screen.getByText(line('old', 0)).closest('del')).toBeVisible()
  expect(screen.getByText(line('new', 1499)).closest('ins')).toBeVisible()
}, 5000)
