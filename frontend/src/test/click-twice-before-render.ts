import { act, fireEvent } from '@testing-library/react'

export function clickTwiceBeforeRender(button: HTMLElement) {
  act(() => {
    fireEvent.click(button)
    fireEvent.click(button)
  })
}
