import { useQueryClient } from '@tanstack/react-query'
import { useLayoutEffect, useRef, useState } from 'react'

import { AccountError, isSessionFailure, tabUser } from '@/api/accounts'
import { chooseRunProfile, type detail, uncertain } from '@/api/rounds'
import { useEnvironment } from '@/domain/environment-context'

import { rereadEnvironment } from './run-request'

export type SaveState = { status: 'idle' | 'saved' | 'failed' } | { status: 'saving'; value: string | null }

/** 저장은 선택 도구줄의 실행 버튼도 막으므로 칸과 도구줄의 부모가 가진다. */
export function useProfileSave(user: string, roundId: string, config: ReturnType<typeof detail>) {
  const client = useQueryClient()
  const { reloadSession } = useEnvironment()
  const [state, setState] = useState<SaveState>({ status: 'idle' })
  const active = useRef(false)
  useLayoutEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])

  async function save(value: string | null) {
    if (state.status === 'saving' || tabUser() !== user) return
    setState({ status: 'saving', value })
    let failure: unknown
    try {
      await chooseRunProfile(roundId, { profileId: value }, crypto.randomUUID())
    } catch (error) {
      failure = error
    }
    const code = failure instanceof AccountError ? failure.code : null
    // 저장하는 사이 다른 탭에서 계정이 바뀌었을 수 있다. 다른 계정이면 그 계정의 값을 읽어 오지 않는다.
    // 탭의 계정이 세션과 다르면 서버는 FORBIDDEN으로 답한다.
    let switched = false
    if (isSessionFailure(failure) || code === 'FORBIDDEN') {
      const current = await reloadSession().catch(() => undefined)
      switched = current !== undefined && current !== user
    }
    if (switched || tabUser() !== user) {
      if (active.current) setState({ status: 'idle' })
      return
    }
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
