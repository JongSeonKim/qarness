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

/** 배치 폭을 정한다. `scale`은 창이 열리는 동안처럼 화면에 걸린 확대·축소 변환이다. */
function stubLineWidth(width: number, widths: Record<string, number>, scale = 1) {
  const isLine = (element: Element) => element.querySelector(':scope > [aria-hidden="true"]') !== null
  const layoutWidth = (element: Element) => (isLine(element) ? width : (widths[element.textContent ?? ''] ?? 0))
  const computedStyle = window.getComputedStyle.bind(window)
  vi.spyOn(window, 'getComputedStyle').mockImplementation((element, pseudo) =>
    Object.defineProperty(computedStyle(element, pseudo), 'width', { value: `${layoutWidth(element)}px` }),
  )
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const scaled = layoutWidth(this) * scale
    return {
      width: scaled,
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
    return isLine(this) ? width : 0
  })
}

test('보이는 태그 수와 +N은 태그 폭과 +N 폭을 더해 계산한다', () => {
  stubLineWidth(70, { 결제: 30, 배송: 30, 주문: 30, 회원: 30, '+8': 26 })
  render(<CategoryTags categories={categories} />)

  const visible = (name: string) =>
    screen.getAllByText(name).filter((element) => element.closest('[aria-hidden="true"]') === null)
  expect(visible('결제')).toHaveLength(1)
  expect(visible('배송')).toHaveLength(0)
  const more = screen.getByRole('button', { name: '분류 3개 더 보기. 전체 분류: 결제, 배송, 주문, 회원' })
  expect(more).toHaveTextContent('+3')
})

test('한 태그도 칸에 들지 않으면 말줄임 태그 하나와 남은 수를 보인다', () => {
  stubLineWidth(60, { '아주 긴 분류 이름': 80, 회원: 30, '+8': 26 })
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

const chipWidths = { 검색: 39, 결제: 39, '+8': 26, '+88': 33 }

// +N은 가장 넓은 한 자리(「+8」)로 잰다. 분류가 11개면 두 자리까지 나올 수 있어 「+88」로 잰다.
test.each([
  { count: 10, hidden: 8 },
  { count: 11, hidden: 10 },
])('분류 $count개는 가장 긴 +N이 들어가게 $hidden개를 접는다', ({ count, hidden }) => {
  const names = ['검색', '결제', ...Array.from({ length: count - 2 }, (_, index) => `회원${index}`)]
  // 116px 칸에 초점 테두리 여백 6px을 더한 폭이다.
  stubLineWidth(122, { ...chipWidths, ...Object.fromEntries(names.slice(2).map((name) => [name, 39])) })
  render(<CategoryTags categories={names.map((name, index) => ({ id: `cat-${index}`, name }))} />)

  const more = screen.getByRole('button', { name: new RegExp(`^분류 ${hidden}개 더 보기`) })
  expect(more).toHaveTextContent(`+${hidden}`)
})

test('확대·축소 변환이 걸린 채로 재도 보이는 태그 수가 같다', () => {
  const names = ['검색', '결제', ...Array.from({ length: 8 }, (_, index) => `회원${index}`)]
  // 고르기 표의 148px 칸이다. 0.95배로 줄어든 태그 폭을 그대로 더하면 셋이 들어가 보인다.
  stubLineWidth(154, { ...chipWidths, ...Object.fromEntries(names.slice(2).map((name) => [name, 39])) }, 0.95)
  render(<CategoryTags categories={names.map((name, index) => ({ id: `cat-${index}`, name }))} />)

  expect(screen.getByRole('button', { name: /^분류 8개 더 보기/ })).toHaveTextContent('+8')
})
