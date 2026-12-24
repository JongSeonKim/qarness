import { onlineManager, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useRef, useState, useSyncExternalStore } from 'react'

import { isAccessBlockedQuery } from '@/api/access-blocked'
import { AccountError, isSessionFailure, isUnreachable } from '@/api/accounts'
import { environmentQuery } from '@/api/daemon'

import { EnvironmentContext } from './environment-context'

/** 실시간 신호가 없는 동안 상태를 다시 읽는 간격이다. */
const refreshInterval = 15_000

const subscribeOnline = (listener: () => void) => onlineManager.subscribe(listener)
const isOnline = () => onlineManager.isOnline()

export function EnvironmentProvider({
  userId,
  onSessionLost,
  children,
}: {
  userId: string
  onSessionLost: () => void
  children: ReactNode
}) {
  const client = useQueryClient()
  const options = environmentQuery(userId)
  const query = useQuery({ ...options, refetchInterval: refreshInterval })
  const online = useSyncExternalStore(subscribeOnline, isOnline)
  const [offlineAt, setOfflineAt] = useState(0)
  const [retrying, setRetrying] = useState(false)

  useEffect(
    () =>
      onlineManager.subscribe((next) => {
        if (!next) setOfflineAt(Date.now())
      }),
    [],
  )

  // 값이 없는 조회는 다시 읽는 동안 오류를 비운다. 화면이 깜빡이지 않게 마지막 결과를 붙들어 둔다.
  const [settledError, setSettledError] = useState<unknown>(null)
  if (!query.isPending && settledError !== query.error) setSettledError(query.error)
  const rereading = query.isPending && query.errorUpdateCount > 0
  const error: unknown = rereading ? settledError : query.error

  const unreachable = isUnreachable(error)
  // 브라우저가 다시 온라인이어도 서버에서 답을 받기 전까지는 끊긴 것으로 본다.
  const resyncing = offlineAt > 0 && Math.max(query.dataUpdatedAt, unreachable ? 0 : query.errorUpdatedAt) < offlineAt
  const disconnected = !online || unreachable || resyncing

  // 서버에만 닿지 않았던 경우다. 브라우저가 다시 온라인이 될 때는 조회들이 스스로 다시 읽는다.
  const serverLost = online && unreachable && !resyncing
  const wasServerLost = useRef(false)
  useEffect(() => {
    if (serverLost) wasServerLost.current = true
    if (disconnected || !wasServerLost.current) return
    wasServerLost.current = false
    // 끊긴 동안 놓친 변경이 있을 수 있으니 열린 화면을 다시 읽는다.
    void client.invalidateQueries({ predicate: (item) => item.queryKey[0] !== options.queryKey[0] })
  }, [serverLost, disconnected, client, options.queryKey])

  const sessionLost = isSessionFailure(error)
  const lost = useRef(onSessionLost)
  useEffect(() => {
    lost.current = onSessionLost
  })
  useEffect(() => {
    if (sessionLost) lost.current()
  }, [sessionLost])

  const unavailable = error instanceof AccountError && error.code === 'UNAVAILABLE' && error.answered
  const hidden = unavailable || isAccessBlockedQuery(client, options.queryKey)

  async function retry() {
    if (retrying) return
    setRetrying(true)
    try {
      await query.refetch({ cancelRefetch: false })
    } finally {
      setRetrying(false)
    }
  }

  return (
    <EnvironmentContext
      value={{
        view: hidden ? undefined : query.data,
        error,
        pending: query.isPending && !rereading,
        disconnected,
        reconnecting: disconnected && (retrying || (online && resyncing && query.isFetching)),
        asOf: query.dataUpdatedAt,
        retry: () => void retry(),
      }}
    >
      {children}
    </EnvironmentContext>
  )
}
