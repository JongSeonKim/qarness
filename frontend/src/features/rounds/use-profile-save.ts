import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { AccountError, isSessionFailure, tabUser } from '@/api/accounts'
import { chooseRunProfile, type detail, uncertain } from '@/api/rounds'
import { confirmSession, useEnvironment } from '@/domain/environment-context'
import { useMountedRef } from '@/ui/use-mounted-ref'

import { rereadEnvironment } from './run-request'

export type SaveState = { status: 'idle' | 'saved' | 'failed' } | { status: 'saving'; value: string | null }

/** 저장은 선택 도구줄의 실행 버튼도 막으므로 칸과 도구줄의 부모가 가진다. */
export function useProfileSave(user: string, roundId: string, config: ReturnType<typeof detail>) {
  const client = useQueryClient()
  const { reloadSession } = useEnvironment()
  const [state, setState] = useState<SaveState>({ status: 'idle' })
  const active = useMountedRef()

  async function save(value: string | null) {
    if (state.status === 'saving' || tabUser() !== user) return
    setState({ status: 'saving', value })
    let failure: unknown
    let switched = false
    try {
      await chooseRunProfile(roundId, { profileId: value }, crypto.randomUUID())
    } catch (error) {
      const session = await confirmSession(error, user, reloadSession)
      if (session.state === 'failed') {
        if (active.current) setState({ status: 'failed' })
        return
      }
      switched = session.state === 'left'
      if (!switched && isSessionFailure(error)) {
        const current = await reloadSession().catch(() => undefined)
        switched = current !== undefined && current !== user
      }
      failure = error
    }
    if (switched || tabUser() !== user) {
      if (active.current) setState({ status: 'idle' })
      return
    }
    const code = failure instanceof AccountError ? failure.code : null
    if (code === 'PROFILE_UNAVAILABLE') rereadEnvironment(client, user)
    // 회차 버전이 그대로라 먼저 보낸 조회의 답을 거를 수 없으므로 취소하고 다시 읽는다.
    await client.cancelQueries({ queryKey: config.queryKey })
    if (!failure) {
      client.setQueryData(
        config.queryKey,
        (row) => row && { ...row, myProfiles: { review: null, ...row.myProfiles, tc: value } },
      )
    }
    const reread = client.invalidateQueries({ queryKey: config.queryKey })
    // 답을 받지 못했으면 저장됐을 수 있다. 다시 읽은 값이 고른 값이면 저장한 것이다.
    if (failure && uncertain(failure)) {
      await reread
      if (client.getQueryData(config.queryKey)?.myProfiles?.tc === value) failure = undefined
    }
    if (active.current) setState({ status: failure ? 'failed' : 'saved' })
  }

  return { state, save }
}
