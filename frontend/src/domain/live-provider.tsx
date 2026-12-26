import { useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useState } from 'react'

import { createLiveConnection } from './live-connection'
import { LiveContext } from './live-context'

/** 로그인한 계정의 변경 신호 연결을 화면이 떠 있는 동안 둔다. 계정이 바뀌면 `key`로 새로 연다. */
export function LiveProvider({
  userId,
  paused,
  waitForProject,
  children,
}: {
  userId: string
  /** 세션이 끝나 다시 로그인하기를 기다린다. */
  paused: boolean
  waitForProject: boolean
  children: ReactNode
}) {
  const client = useQueryClient()
  const [live] = useState(() => createLiveConnection(client, userId))
  useEffect(() => {
    live.waitForInitialProject(waitForProject)
  }, [live, waitForProject])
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
