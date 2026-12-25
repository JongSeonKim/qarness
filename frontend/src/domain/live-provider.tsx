import { useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useState } from 'react'

import { createLiveConnection } from './live-connection'
import { LiveContext } from './live-context'

/** 로그인한 계정의 변경 신호 연결을 화면이 떠 있는 동안 둔다. 계정이 바뀌면 `key`로 새로 연다. */
export function LiveProvider({ userId, children }: { userId: string; children: ReactNode }) {
  const client = useQueryClient()
  const [live] = useState(() => createLiveConnection(client, userId))
  useEffect(() => {
    live.start()
    return () => live.stop()
  }, [live])
  return <LiveContext value={live}>{children}</LiveContext>
}
