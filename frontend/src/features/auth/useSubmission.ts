import { useEffect, useRef, useState } from 'react'

import { ApiError } from '@/api/console'

export function useSubmission() {
  const inFlight = useRef(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>()
  const [retryAfter, setRetryAfter] = useState<number>()

  useEffect(() => {
    if (!retryAfter) return
    const timer = setTimeout(() => setRetryAfter(undefined), retryAfter * 1000)
    return () => clearTimeout(timer)
  }, [retryAfter])

  async function run(action: () => Promise<void>, onFailure?: (error: unknown) => void) {
    if (inFlight.current || retryAfter) return
    inFlight.current = true
    setPending(true)
    setError(undefined)
    try {
      await action()
    } catch (failure) {
      setError(failure)
      if (failure instanceof ApiError && failure.status === 429) setRetryAfter(failure.retryAfter)
      onFailure?.(failure)
    } finally {
      setPending(false)
      inFlight.current = false
    }
  }

  return { pending, error, retryAfter, clearError: () => setError(undefined), run }
}

export function submissionMessage(error: unknown, messages: Readonly<Record<string, string>>, retryAfter?: number) {
  if (!error) return undefined
  if (error instanceof ApiError) {
    if (error.status === 429) {
      return retryAfter
        ? `요청이 너무 많습니다. ${retryAfter}초 뒤 다시 시도하세요.`
        : '요청이 너무 많습니다. 잠시 뒤 다시 시도하세요.'
    }
    if (error.code && Object.hasOwn(messages, error.code)) return messages[error.code]
  }
  return '요청을 완료하지 못했습니다. 다시 시도하세요.'
}
