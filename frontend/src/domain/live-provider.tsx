import { useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useState } from 'react'

import { createLiveConnection } from './live-connection'
import { LiveContext } from './live-context'

// 계정이 바뀌면 이전 연결의 커서가 이어지지 않도록 key로 새로 연다.
export function LiveProvider({ userId, paused, children }: { userId: string; paused: boolean; children: ReactNode }) {
  const client = useQueryClient()
  const [live] = useState(() => createLiveConnection(client, userId))
  useEffect(() => {
    live.start()
    return () => live.stop()
  }, [live])
  useEffect(() => {
    if (!paused) return
    live.pause()
    return () => live.resume()
  }, [live, paused])
  return <LiveContext value={live}>{children}</LiveContext>
}
