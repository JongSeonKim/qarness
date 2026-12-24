import { useQueryClient } from '@tanstack/react-query'
import { useRef } from 'react'

import { AccountError, isUnreachable, tabUser } from '@/api/accounts'
import { environmentQuery } from '@/api/daemon'
import { useEnvironment } from '@/domain/environment-context'

export const unansweredWrite = '저장 결과를 확인하지 못했습니다. 연결을 확인한 뒤 다시 시도하세요.'

const messages: Record<string, string> = {
  STALE_GENERATION: '연결된 PC가 바뀌었습니다. 내용을 확인하고 다시 눌러 주세요.',
  NOT_CONNECTED: 'PC 연결이 끊겼습니다. 연결되면 다시 시도하세요.',
  UPDATE_REQUIRED: 'PC의 실행 환경을 업데이트한 뒤 다시 시도하세요.',
  REQUEST_CHANGED: '요청이 겹쳤습니다. 다시 눌러 주세요.',
  WRONG_OWNER: '다른 계정으로 로그인돼 있습니다. 다시 로그인하세요.',
  UNAVAILABLE: '서버가 지금 저장할 수 없습니다. 잠시 뒤 다시 시도하세요.',
}

/** 서버가 답한 거절의 코드다. 답을 잃었으면 null이다. */
export function refusalCode(error: unknown) {
  return error instanceof AccountError && !isUnreachable(error) ? error.code : null
}

export function writeProblem(code: string | null) {
  if (code === null) return unansweredWrite
  return messages[code] ?? '요청을 완료하지 못했습니다. 최신 상태를 확인한 뒤 다시 시도하세요.'
}

/** 프로필과 프로바이더 저장이 함께 쓰는 요청 키와 다시 읽기다. */
export function useSettingsWrite() {
  const { userId, reloadSession } = useEnvironment()
  const client = useQueryClient()
  const attempt = useRef<{ fingerprint: string; key: string } | null>(null)
  // 저장하는 사이 다른 탭에서 계정이 바뀌었다. 그 계정의 값을 이 계정의 조회에 읽어 오지 않는다.
  const switched = useRef(false)
  const startedAs = useRef<string | null>(null)

  /** 같은 내용을 다시 보내면 같은 키를 쓰고, 내용이 바뀌면 새 키를 쓴다. */
  async function send<T>(content: unknown, write: (key: string) => Promise<T>) {
    const fingerprint = JSON.stringify(content)
    if (attempt.current?.fingerprint !== fingerprint) attempt.current = { fingerprint, key: crypto.randomUUID() }
    startedAs.current = tabUser()
    try {
      const result = await write(attempt.current.key)
      attempt.current = null
      return result
    } catch (error) {
      const code = refusalCode(error)
      if (code === 'REQUEST_CHANGED') attempt.current = null
      // 탭의 계정이 세션과 다르면 서버는 FORBIDDEN으로 답한다. 무엇을 읽기 전에 세션부터 확인한다.
      if (code === 'FORBIDDEN') {
        if ((await reloadSession()) !== userId) switched.current = true
        else if (tabUser() !== userId) throw new AccountError('WRONG_OWNER', 0, 403)
      }
      throw error
    }
  }

  /** 칩, 현황, 홈이 함께 쓰는 조회를 다시 읽는다. 새로 읽지 못했으면 undefined다. */
  async function reread() {
    if (switched.current) return undefined
    const { queryKey } = environmentQuery(userId)
    const before = client.getQueryState(queryKey)?.dataUpdateCount ?? 0
    await client.invalidateQueries({ queryKey })
    const state = client.getQueryState(queryKey)
    return state && state.dataUpdateCount > before ? state.data : undefined
  }

  /** 그사이 이 탭의 계정이 바뀌었으면 결과를 알리지 않는다. */
  const stale = () => switched.current || (tabUser() !== null && tabUser() !== startedAs.current)

  return { send, reread, stale }
}
