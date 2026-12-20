import { act, fireEvent } from '@testing-library/react'

export function clickTwiceBeforeRender(button: HTMLElement) {
  // 첫 클릭으로 잠금 상태가 렌더링되기 전에 두 번째 클릭도 전달한다.
  act(() => {
    fireEvent.click(button)
    fireEvent.click(button)
  })
}
