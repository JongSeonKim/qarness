import type { KeyboardEvent } from 'react'
export function composing(event: KeyboardEvent<HTMLInputElement>) {
  return event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || event.keyCode === 229
}

export function revealOption(listElement: HTMLElement | null, activeId: string | null | undefined) {
  if (!listElement || !activeId) return
  const option = document.getElementById(activeId)
  if (!option) return
  const listRect = listElement.getBoundingClientRect()
  const optionRect = option.getBoundingClientRect()
  if (optionRect.height >= listRect.height) {
    if (optionRect.top !== listRect.top) listElement.scrollTop += optionRect.top - listRect.top
    return
  }
  if (optionRect.top < listRect.top) listElement.scrollTop += optionRect.top - listRect.top
  else if (optionRect.bottom > listRect.bottom) listElement.scrollTop += optionRect.bottom - listRect.bottom
}
