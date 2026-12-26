import { useQueryClient } from '@tanstack/react-query'
import { useRef } from 'react'

import { AccountError, isUnreachable, tabUser } from '@/api/accounts'
import { environmentQuery } from '@/api/daemon'
import { confirmSession, useEnvironment } from '@/domain/environment-context'

const unansweredWrite = '저장 결과를 확인하지 못했습니다. 연결을 확인한 뒤 다시 시도하세요.'

const messages: Record<string, string> = {
  STALE_GENERATION: '연결된 PC가 바뀌었습니다. 내용을 확인하고 다시 눌러 주세요.',
  NOT_CONNECTED: 'PC 연결이 끊겼습니다. 연결되면 다시 시도하세요.',
  UPDATE_REQUIRED: 'PC의 실행 환경을 업데이트한 뒤 다시 시도하세요.',
  REQUEST_CHANGED: '요청이 겹쳤습니다. 다시 눌러 주세요.',
  WRONG_OWNER: '다른 계정으로 로그인돼 있습니다. 다시 로그인하세요.',
  UNAVAILABLE: '서버가 지금 저장할 수 없습니다. 잠시 뒤 다시 시도하세요.',
}

export function refusalCode(error: unknown) {
  return error instanceof AccountError && !isUnreachable(error) ? error.code : null
}

export function writeProblem(code: string | null) {
  if (code === null) return unansweredWrite
  return messages[code] ?? '요청을 완료하지 못했습니다. 최신 상태를 확인한 뒤 다시 시도하세요.'
}

export function useSettingsWrite() {
  const { userId, reloadSession } = useEnvironment()
  const client = useQueryClient()
  const attempt = useRef<{ fingerprint: string; key: string } | null>(null)
  // 저장하는 사이 다른 탭에서 계정이 바뀌었다. 그 계정의 값을 이 계정의 조회에 읽어 오지 않는다.
  const switched = useRef(false)

  // 응답을 잃은 저장을 중복 처리하지 않도록 같은 내용으로 재시도할 때만 요청 키를 재사용한다.
  async function send<T>(content: unknown, write: (key: string) => Promise<T>) {
    const fingerprint = JSON.stringify(content)
    if (attempt.current?.fingerprint !== fingerprint) attempt.current = { fingerprint, key: crypto.randomUUID() }
    switched.current = false
    try {
      const result = await write(attempt.current.key)
      attempt.current = null
      return result
    } catch (error) {
      const code = refusalCode(error)
      if (code === 'REQUEST_CHANGED') attempt.current = null
      const session = await confirmSession(error, userId, reloadSession)
      if (session.state === 'left') switched.current = true
      if (session.state === 'failed') throw session.error
      throw error
    }
  }

  async function reread() {
    if (stale()) return undefined
    const { queryKey } = environmentQuery(userId)
    const before = client.getQueryState(queryKey)?.dataUpdateCount ?? 0
    await client.invalidateQueries({ queryKey })
    const state = client.getQueryState(queryKey)
    return state && state.dataUpdateCount > before ? state.data : undefined
  }

  const stale = () => switched.current || (tabUser() !== null && tabUser() !== userId)

  return { send, reread, stale }
}
