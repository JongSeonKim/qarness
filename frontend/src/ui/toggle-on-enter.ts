import type { KeyboardEvent } from 'react'

// Radix 체크박스는 Enter를 무시하므로 폼을 제출하지 않고 선택을 바꾸도록 직접 처리한다.
export function toggleOnEnter(event: KeyboardEvent<HTMLButtonElement>) {
  if (event.key !== 'Enter') return
  event.preventDefault()
  if (event.repeat || event.nativeEvent.isComposing || event.keyCode === 229) return
  event.currentTarget.click()
}
