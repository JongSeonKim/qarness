import { onlineManager, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useRef, useState, useSyncExternalStore } from 'react'

import { isAccessBlockedQuery } from '@/api/access-blocked'
import { AccountError, isServerUnavailable, isUnreachable } from '@/api/accounts'
import { environmentQuery } from '@/api/daemon'
import type { EnvironmentView, SavedProfile } from '@/api/schema.gen'

import { EnvironmentContext } from './environment-context'

/** 실시간 신호가 없는 동안 상태를 다시 읽는 간격이다. PC의 연결을 기다리는 동안에는 짧다. */
const refreshInterval = { waiting: 2_000, otherwise: 15_000 }

const subscribeOnline = (listener: () => void) => onlineManager.subscribe(listener)
const isOnline = () => onlineManager.isOnline()

interface Written {
  profile: SavedProfile
  /** 저장을 보낼 때 목록에 없던 프로필은 이 시각에 읽은 값에 없어도 보인다. 있던 프로필은 null이다. */
  unlistedAt: number | null
}

function withWritten(view: EnvironmentView, written: Written[], readAt: number): EnvironmentView {
  if (written.length === 0) return view
  const profiles = new Map(view.profiles.map((profile) => [profile.profileId, profile]))
  for (const { profile, unlistedAt } of written) {
    // 읽은 리비전이 더 낮으면 저장 전 값이다. 있던 프로필이 목록에서 빠졌으면 지워진 것이다.
    const read = profiles.get(profile.profileId)
    if (read ? read.revision < profile.revision : unlistedAt === readAt) profiles.set(profile.profileId, profile)
  }
  return { ...view, profiles: [...profiles.values()] }
}

export function EnvironmentProvider({
  userId,
  onSessionLost,
  reloadSession,
  children,
}: {
  userId: string
  onSessionLost: () => void
  reloadSession: () => Promise<string | null>
  children: ReactNode
}) {
  const client = useQueryClient()
  const options = environmentQuery(userId)
  const query = useQuery({
    ...options,
    refetchInterval: ({ state }) => (state.data?.pendingPairing ? refreshInterval.waiting : refreshInterval.otherwise),
  })
  const online = useSyncExternalStore(subscribeOnline, isOnline)
  // 마지막으로 끊긴 시각이다. 끊긴 적이 없거나 돌아와 다시 읽기까지 마쳤으면 null이다.
  const [lostAt, setLostAt] = useState<number | null>(null)
  const [retrying, setRetrying] = useState(false)

  useEffect(
    () =>
      onlineManager.subscribe((next) => {
        if (!next) setLostAt(Date.now())
      }),
    [],
  )

  // 값이 없는 조회는 다시 읽는 동안 오류를 비운다. 화면이 깜빡이지 않게 마지막 결과를 붙들어 둔다.
  const [settledError, setSettledError] = useState<unknown>(null)
  if (!query.isPending && settledError !== query.error) setSettledError(query.error)
  const rereading = query.isPending && query.errorUpdateCount > 0
  const error: unknown = rereading ? settledError : query.error

  const unreachable = isUnreachable(error)
  if (unreachable && query.errorUpdatedAt > (lostAt ?? 0)) setLostAt(query.errorUpdatedAt)
  // 브라우저가 다시 온라인이어도 서버에서 답을 받기 전까지는 끊긴 것으로 본다.
  const disconnected = !online || unreachable || lostAt !== null
  const answered =
    lostAt !== null && online && !unreachable && Math.max(query.dataUpdatedAt, query.errorUpdatedAt) >= lostAt

  // 끊긴 원인과 관계없이, 답을 받으면 열린 화면을 한 번 다시 읽고 나서 끊김을 거둔다.
  const scope = options.queryKey[0]
  useEffect(() => {
    if (!answered) return
    let current = true
    void client
      .invalidateQueries(
        {
          // 브라우저가 온라인이 되며 이미 새로 읽은 조회는 두 번 읽지 않는다.
          predicate: (item) =>
            item.queryKey[0] !== scope && (item.state.status === 'error' || item.state.dataUpdatedAt <= lostAt),
        },
        { cancelRefetch: false },
      )
      .finally(() => {
        if (current) setLostAt(null)
      })
    return () => {
      current = false
    }
  }, [answered, lostAt, client, scope])

  // 만료로 거절된 조회는 요청을 보내는 자리에서 처리한다.
  const passwordRequired = error instanceof AccountError && error.code === 'PASSWORD_CHANGE_REQUIRED'
  const lost = useRef(onSessionLost)
  useEffect(() => {
    lost.current = onSessionLost
  })
  useEffect(() => {
    if (passwordRequired) lost.current()
  }, [passwordRequired])

  const hidden = isServerUnavailable(error) || isAccessBlockedQuery(client, options.queryKey)

  // 저장은 됐는데 다시 읽지 못했으면 읽어 둔 값이 저장 전 것일 수 있다.
  const [written, setWritten] = useState<Written[]>([])
  function beforeSave() {
    const listed = new Set(client.getQueryData(options.queryKey)?.profiles.map((profile) => profile.profileId))
    return (profile: SavedProfile) => {
      const readAt = client.getQueryState(options.queryKey)?.dataUpdatedAt ?? 0
      const unlistedAt = listed.has(profile.profileId) ? null : readAt
      setWritten((current) => [
        ...current.filter((item) => item.profile.profileId !== profile.profileId),
        { profile, unlistedAt },
      ])
    }
  }
  const view = query.data && withWritten(query.data, written, query.dataUpdatedAt)

  async function retry() {
    if (retrying || answered) return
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
        userId,
        view: hidden ? undefined : view,
        error,
        pending: query.isPending && !rereading,
        disconnected,
        // 스스로 다시 읽는 동안에는 띠의 문구를 바꾸지 않는다.
        reconnecting: answered || (disconnected && retrying),
        asOf: query.dataUpdatedAt,
        retry: () => void retry(),
        reloadSession,
        beforeSave,
      }}
    >
      {children}
    </EnvironmentContext>
  )
}
