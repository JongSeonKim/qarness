import type { KeyboardEvent } from 'react'

/** Radix 체크칸이 무시하는 Enter도 Space처럼 선택을 켜고 끈다. 폼은 제출하지 않는다. */
export function toggleOnEnter(event: KeyboardEvent<HTMLButtonElement>) {
  if (event.key !== 'Enter') return
  event.preventDefault()
  if (event.repeat || event.nativeEvent.isComposing || event.keyCode === 229) return
  event.currentTarget.click()
}
