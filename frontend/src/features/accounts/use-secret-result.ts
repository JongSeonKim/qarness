import { type RefObject, useCallback, useId, useRef, useState } from 'react'

export function useSecretResult(showingResult: boolean, pendingRef: RefObject<boolean>) {
  const [acknowledged, setAcknowledged] = useState(false)
  const [copyStatus, setCopyStatus] = useState('')
  const [closeHint, setCloseHint] = useState('')
  const copyToken = useRef(0)
  const acknowledgement = useRef<HTMLButtonElement>(null)
  const acknowledgementId = useId()

  const resetResult = useCallback(() => {
    copyToken.current += 1
    setAcknowledged(false)
    setCopyStatus('')
    setCloseHint('')
  }, [])

  function allowClose(event?: Event) {
    if (pendingRef.current) {
      event?.preventDefault()
      return false
    }
    if (showingResult && !acknowledged) {
      event?.preventDefault()
      setCloseHint('닫으려면 복사했거나 전달했는지 확인하세요.')
      acknowledgement.current?.focus()
      return false
    }
    return true
  }

  function onCheckedChange(checked: boolean | 'indeterminate') {
    const next = checked === true
    setAcknowledged(next)
    if (next) setCloseHint('')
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

  return {
    resetResult,
    allowClose,
    result: { acknowledged, acknowledgement, acknowledgementId, onCheckedChange, copy, copyStatus, closeHint },
  }
}
