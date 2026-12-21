import { cleanup } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'

import { revealErrorInMain } from '@/ui/main-scroll'

afterEach(() => {
  cleanup()
  document.body.replaceChildren()
  vi.restoreAllMocks()
})

function rect(top: number, bottom: number): DOMRect {
  return {
    top,
    bottom,
    left: 0,
    right: 0,
    width: 100,
    height: bottom - top,
    x: 0,
    y: top,
    toJSON: () => ({}),
  }
}

function setup(initialScrollTop: number) {
  const main = document.createElement('main')
  main.setAttribute('data-scroll-restoration-id', 'main')
  const field = document.createElement('textarea')
  const error = document.createElement('p')
  main.append(field, error)
  document.body.append(main)
  main.scrollTop = initialScrollTop
  vi.spyOn(window, 'getComputedStyle').mockImplementation(
    (element) => ({ scrollPaddingTop: element === main ? '57px' : '0px' }) as CSSStyleDeclaration,
  )
  vi.spyOn(main, 'getBoundingClientRect').mockReturnValue(rect(56, 442))
  return { main, field, error }
}

test('보이는 영역보다 큰 칸이 위쪽으로 벗어나면 입력 칸 아래쪽과 오류가 보이게 스크롤한다', () => {
  const { main, field, error } = setup(600)
  vi.spyOn(field, 'getBoundingClientRect').mockReturnValue(rect(-650, -190))
  vi.spyOn(error, 'getBoundingClientRect').mockReturnValue(rect(-180, -160))

  revealErrorInMain(field, error)

  expect(main.scrollTop).toBe(600 + (-160 - 434))
})

test('보이는 영역보다 큰 칸의 아래쪽이 이미 보이면 스크롤하지 않는다', () => {
  const { main, field, error } = setup(600)
  vi.spyOn(field, 'getBoundingClientRect').mockReturnValue(rect(-300, 150))
  vi.spyOn(error, 'getBoundingClientRect').mockReturnValue(rect(160, 180))

  revealErrorInMain(field, error)

  expect(main.scrollTop).toBe(600)
})

test('보이는 영역보다 큰 칸이 아래쪽으로 벗어나면 아래쪽을 보이게 스크롤한다', () => {
  const { main, field, error } = setup(0)
  vi.spyOn(field, 'getBoundingClientRect').mockReturnValue(rect(300, 650))
  vi.spyOn(error, 'getBoundingClientRect').mockReturnValue(rect(660, 680))

  revealErrorInMain(field, error)

  expect(main.scrollTop).toBe(680 - 434)
})

test('칸과 오류가 함께 들어가고 이미 보이면 스크롤하지 않는다', () => {
  const { main, field, error } = setup(120)
  vi.spyOn(field, 'getBoundingClientRect').mockReturnValue(rect(200, 240))
  vi.spyOn(error, 'getBoundingClientRect').mockReturnValue(rect(250, 270))

  revealErrorInMain(field, error)

  expect(main.scrollTop).toBe(120)
})
