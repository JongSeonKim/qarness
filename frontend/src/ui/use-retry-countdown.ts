import { useCallback, useEffect, useState } from 'react'

// 429의 Retry-After 동안 남은 초를 센다. 가려졌던 탭으로 돌아오면 지금 시각으로 다시 맞춘다.
export function useRetryCountdown() {
  const [retryAt, setRetryAt] = useState<number | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const remaining = retryAt === null ? 0 : Math.max(0, Math.ceil((retryAt - now) / 1000))

  useEffect(() => {
    if (retryAt === null) return
    let timeout: number | undefined
    const clear = () => {
      if (timeout === undefined) return
      window.clearTimeout(timeout)
      timeout = undefined
    }
    const tick = () => {
      const current = Date.now()
      setNow(current)
      const left = retryAt - current
      if (left <= 0) return
      timeout = window.setTimeout(tick, left % 1000 || 1000)
    }
    tick()
    const restore = () => {
      clear()
      tick()
    }
    document.addEventListener('visibilitychange', restore)
    return () => {
      clear()
      document.removeEventListener('visibilitychange', restore)
    }
  }, [retryAt])

  const start = useCallback((seconds: number) => {
    const current = Date.now()
    setNow(current)
    setRetryAt(seconds > 0 ? current + seconds * 1000 : null)
  }, [])
  const reset = useCallback(() => setRetryAt(null), [])

  return { remaining, start, reset }
}
