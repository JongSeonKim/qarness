import { useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { flushSync } from 'react-dom'

import { isAccessBlockedQuery } from '@/api/access-blocked'
import { AccountError, isServerUnavailable, isUnreachable } from '@/api/accounts'
import { environmentQuery } from '@/api/daemon'
import type { EnvironmentView, SavedProfile } from '@/api/schema.gen'

import { connectionNoticeId, EnvironmentContext } from './environment-context'
import { useLive } from './live-context'

interface Written {
  profile: SavedProfile
  // 새 프로필은 저장 전 목록에 없으므로 리비전만으로는 삭제 여부를 알 수 없다.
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
  const live = useLive()
  const stream = useSyncExternalStore(live.subscribe, live.state)
  // 커서가 없어 조회와 연결 사이의 변경을 복구할 수 없으므로 연결 시도가 끝난 뒤 읽는다.
  const query = useQuery({ ...options, enabled: stream.ready })

  // 값이 없는 조회는 다시 읽는 동안 오류를 비운다. 화면이 깜빡이지 않게 마지막 결과를 붙들어 둔다.
  const [settledError, setSettledError] = useState<unknown>(null)
  if (!query.isPending && settledError !== query.error) setSettledError(query.error)
  const rereading = query.isPending && query.errorUpdateCount > 0
  const error: unknown = rereading ? settledError : query.error

  const unreachable = isUnreachable(error)
  useEffect(() => {
    if (unreachable) live.unreachable()
  }, [live, unreachable, query.errorUpdatedAt])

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

  return (
    <EnvironmentContext
      value={{
        userId,
        view: hidden ? undefined : view,
        error,
        pending: query.isPending && !rereading,
        disconnected: stream.lost && !stream.quiet,
        reconnecting: stream.reconnecting && !stream.quiet,
        writeBlocked: stream.lost,
        blockWrite(noticeId = connectionNoticeId) {
          const current = live.state()
          if (!current.lost) return false
          // 비동기 확인 중 연결이 끊길 수 있다. 안내가 렌더링된 뒤에야 초점을 옮길 수 있다.
          if (current.quiet) flushSync(live.showDisconnect)
          document.getElementById(noticeId)?.focus()
          return true
        },
        asOf: query.dataUpdatedAt,
        lostAsOf: stream.lostAsOf,
        retry: live.retry,
        reloadSession,
        beforeSave,
      }}
    >
      {children}
    </EnvironmentContext>
  )
}
