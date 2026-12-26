import { type KeyboardEvent, useEffect, useLayoutEffect, useRef } from 'react'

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
 * 마지막 글자의 입력까지 반영한 뒤에 할 제출을 예약한다. 단축키를 누른 칸에 초점이 그대로 있고 그 사이 다른
 * 조작이 없을 때만 제출하고, 아니면 버린다. 조합이 끝나면 `submitSoon`을 스스로 부른다.
 */
function reserveSubmit(form: HTMLFormElement, target: Element) {
  const listeners = new AbortController()
  const { signal } = listeners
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
  /** 지금 처리 중인 이벤트에 딸린 입력이 반영되도록 한 차례 미뤄 제출한다. 다시 부르면 더 미룬다. */
  function submitSoon() {
    window.clearTimeout(timer)
    timer = window.setTimeout(() => {
      cancel()
      if (document.activeElement === target) form.requestSubmit()
    }, 0)
  }
  target.addEventListener('compositionend', submitSoon, { once: true, signal })
  target.addEventListener('blur', cancel, { signal })
  // 누른 곳에 초점이 옮겨 가지 않는 조작도 있다.
  for (const type of ['pointerdown', 'click', 'keydown']) {
    window.addEventListener(type, interrupt, { capture: true, signal })
  }
  return { target, signal, cancel, submitSoon }
}

/**
 * 폼 안의 Ctrl/⌘+Enter를 한 곳에서 받아 제출을 요청한다. 저장할 수 없는 동안(`blocked`) 누른 것은 버리고,
 * 예약한 뒤 저장할 수 없게 되어도 버린다. 반환값은 `<form>`의 `onKeyDown`이다.
 */
export function useSaveShortcut(blocked: boolean, onBlocked?: () => void) {
  const reservation = useRef<ReturnType<typeof reserveSubmit>>(undefined)
  useLayoutEffect(() => {
    if (blocked) reservation.current?.cancel()
  }, [blocked])
  useEffect(() => () => reservation.current?.cancel(), [])

  return function handleKeyDown(event: KeyboardEvent<HTMLFormElement>) {
    if (!isSaveKey(event)) return
    const form = event.currentTarget
    const target = event.target as Element
    // 포털로 띄운 창의 키 입력도 React 트리를 따라 폼까지 올라온다.
    if (!form.contains(target) || !target.matches(SHORTCUT_TARGETS)) return
    event.preventDefault()
    if (event.repeat) return
    if (blocked) {
      onBlocked?.()
      return
    }
    const composing = event.nativeEvent.isComposing
    const reserved = reservation.current
    // 조합을 마치고 기다리는 중에 같은 단축키가 다시 오면 예약을 두고 뒤따르는 입력 뒤로 미룬다.
    if (!composing && reserved?.target === target && !reserved.signal.aborted) {
      reserved.submitSoon()
      return
    }
    reserved?.cancel()
    // 229는 조합이 막 끝난 키다. 마지막 글자의 입력이 아직 반영되지 않았을 수 있다.
    if (!composing && event.keyCode !== 229) {
      form.requestSubmit()
      return
    }
    reservation.current = reserveSubmit(form, target)
    if (!composing) reservation.current.submitSoon()
  }
}
