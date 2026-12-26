import { useCallback, useEffect, useState } from 'react'

// 숨은 탭에서는 타이머가 늦어질 수 있어 돌아오면 현재 시각으로 남은 시간을 다시 계산한다.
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
