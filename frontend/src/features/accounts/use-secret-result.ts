import { type RefObject, useCallback, useRef, useState } from 'react'

export function useSecretResult(showingResult: boolean, pendingRef: RefObject<boolean>) {
  const [copyStatus, setCopyStatus] = useState('')
  const copyToken = useRef(0)

  const resetResult = useCallback(() => {
    copyToken.current += 1
    setCopyStatus('')
  }, [])

  function allowClose(event?: Event) {
    if (!pendingRef.current) return true
    event?.preventDefault()
    return false
  }

  // 원문은 다시 볼 수 없으므로 결과 창은 바깥을 눌러 닫지 않는다.
  function onInteractOutside(event: Event) {
    if (showingResult) event.preventDefault()
    else allowClose(event)
  }

  async function copy(value: string, success: string, failure: string) {
    const token = ++copyToken.current
    let status: string
    try {
      await navigator.clipboard.writeText(value)
      status = success
    } catch {
      status = failure
    }
    if (token === copyToken.current) setCopyStatus(status)
  }

  return { resetResult, allowClose, onInteractOutside, result: { copy, copyStatus } }
}
