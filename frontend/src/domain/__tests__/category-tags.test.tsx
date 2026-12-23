import '@testing-library/jest-dom/vitest'

import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'

import { CategoryTags } from '@/domain/category-tags'

const categories = ['결제', '배송', '주문', '회원'].map((name, index) => ({
  id: `cat-${index}`,
  name,
}))

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function stubLineWidth(width: number, widths: Record<string, number>) {
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const text = this.textContent ?? ''
    return {
      width: widths[text] ?? 0,
      height: 0,
      top: 0,
      left: 0,
      right: 0,
      bottom: 0,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    }
  })
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
    return this.querySelector(':scope > [aria-hidden="true"]') ? width : 0
  })
}

test('보이는 태그 수와 +N은 새 태그와 +N의 실제 폭을 더해 계산한다', () => {
  stubLineWidth(70, { 결제: 30, 배송: 30, 주문: 30, 회원: 30, '+4': 26 })
  render(<CategoryTags categories={categories} />)

  const visible = (name: string) =>
    screen.getAllByText(name).filter((element) => element.closest('[aria-hidden="true"]') === null)
  expect(visible('결제')).toHaveLength(1)
  expect(visible('배송')).toHaveLength(0)
  const more = screen.getByRole('button', { name: '분류 3개 더 보기. 전체 분류: 결제, 배송, 주문, 회원' })
  expect(more).toHaveTextContent('+3')
})

test('한 태그도 칸에 들지 않으면 말줄임 태그 하나와 남은 수를 보인다', () => {
  stubLineWidth(60, { '아주 긴 분류 이름': 80, 회원: 30, '+2': 26 })
  render(
    <CategoryTags
      categories={[
        { id: 'long', name: '아주 긴 분류 이름' },
        { id: 'short', name: '회원' },
      ]}
    />,
  )

  expect(
    screen.getAllByText('아주 긴 분류 이름').filter((element) => element.closest('[aria-hidden="true"]') === null),
  ).toHaveLength(1)
  expect(
    screen.getByRole('button', { name: '분류 1개 더 보기. 전체 분류: 아주 긴 분류 이름, 회원' }),
  ).toHaveTextContent('+1')
})
