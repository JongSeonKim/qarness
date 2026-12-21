import { type KeyboardEvent, useEffect, useRef } from 'react'

/** 저장 단축키를 받는 자리다. 글자 입력칸과 `data-save-shortcut` 안의 버튼이다. */
const SHORTCUT_TARGETS = 'textarea, input:not([type]), input[type="text"], [data-save-shortcut] button'
const MODIFIER_KEYS = ['Control', 'Meta', 'Shift', 'Alt']

function isSaveKey(
  event: Pick<globalThis.KeyboardEvent, 'key' | 'code' | 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey'>,
) {
  // 일부 입력기는 조합 중의 키를 `Process`로 알린다.
  const enter = event.key === 'Enter' || (event.key === 'Process' && event.code.endsWith('Enter'))
  return enter && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey
}

/**
 * 조합이 끝난 뒤 제출한다. 단축키를 누른 칸에 초점이 그대로 있고 그 사이 다른 조작이 없을 때만 제출하고,
 * 아니면 버린다. 반환값은 예약을 취소한다.
 */
function submitAfterComposition(form: HTMLFormElement, target: Element) {
  const listeners = new AbortController()
  let timer: number | undefined
  function cancel() {
    listeners.abort()
    window.clearTimeout(timer)
  }
  function interrupt(event: Event) {
    // 조합 끝에 같은 단축키가 한 번 더 오는 브라우저가 있다.
    if (event instanceof globalThis.KeyboardEvent && (MODIFIER_KEYS.includes(event.key) || isSaveKey(event))) return
    cancel()
  }
  function end() {
    // 마지막 글자의 입력 이벤트가 조합 종료 뒤에 오는 브라우저가 있어 한 차례 미룬다.
    timer = window.setTimeout(() => {
      cancel()
      if (document.activeElement === target) form.requestSubmit()
    }, 0)
  }
  const { signal } = listeners
  target.addEventListener('compositionend', end, { once: true, signal })
  target.addEventListener('blur', cancel, { signal })
  // 누른 곳에 초점이 옮겨 가지 않는 조작도 있다.
  for (const type of ['pointerdown', 'click', 'keydown']) {
    window.addEventListener(type, interrupt, { capture: true, signal })
  }
  return cancel
}

/** 폼 안의 Ctrl/⌘+Enter를 한 곳에서 받아 제출을 요청한다. 반환값은 `<form>`의 `onKeyDown`이다. */
export function useSaveShortcut() {
  const cancelScheduled = useRef<() => void>(undefined)
  useEffect(() => () => cancelScheduled.current?.(), [])

  return function handleKeyDown(event: KeyboardEvent<HTMLFormElement>) {
    if (!isSaveKey(event)) return
    const form = event.currentTarget
    const target = event.target as Element
    // 포털로 띄운 창의 키 입력도 React 트리를 따라 폼까지 올라온다.
    if (!form.contains(target) || !target.matches(SHORTCUT_TARGETS)) return
    event.preventDefault()
    if (event.repeat) return
    cancelScheduled.current?.()
    // 조합 중인 글자는 아직 값에 다 반영되지 않았다.
    if (event.nativeEvent.isComposing) cancelScheduled.current = submitAfterComposition(form, target)
    else form.requestSubmit()
  }
}
