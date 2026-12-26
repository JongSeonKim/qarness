import { createContext, type MouseEvent, useContext } from 'react'

import { keepsAccount, needsSessionCheck, tabUser } from '@/api/accounts'
import type { EnvironmentView, SavedProfile } from '@/api/schema.gen'

import { offlineButtonStyle, type OfflineButtonVariant } from './offline-button'

export const connectionNoticeId = 'server-connection-notice'

export interface EnvironmentStore {
  userId: string
  view: EnvironmentView | undefined
  error: unknown
  pending: boolean
  // 탭 복귀 직후 끊김 안내가 없어도 재동기화 전에는 화면의 값이 오래됐을 수 있다.
  writeBlocked: boolean
  blockWrite: (noticeId?: string) => boolean
  disconnected: boolean
  reconnecting: boolean
  asOf: number
  lostAsOf: number
  retry: () => void
  // 다른 탭에서 로그인하면 세션과 이 탭의 계정이 달라질 수 있다.
  reloadSession: () => Promise<string | null>
  // 저장 후 재조회가 실패해도 새로 만든 프로필과 삭제된 프로필을 구별하려면 저장 전 목록이 필요하다.
  beforeSave: () => (saved: SavedProfile) => void
}

export const EnvironmentContext = createContext<EnvironmentStore | null>(null)

export function useEnvironment() {
  const store = useContext(EnvironmentContext)
  if (!store) throw new Error('EnvironmentProvider 밖에서는 실행 환경을 읽을 수 없습니다.')
  return store
}

// 권한 거절이나 암호 변경 요구는 다른 탭의 로그인 때문일 수 있다. 이 탭의 계정도 바뀌었다면 이전 쓰기로 새 세션을 갱신하지 않는다.
export async function confirmSession(
  error: unknown,
  userId: string,
  reloadSession: EnvironmentStore['reloadSession'],
): Promise<{ state: 'other' | 'same' | 'left' } | { state: 'failed'; error: Error }> {
  const currentTabUser = tabUser()
  if (currentTabUser !== null && currentTabUser !== userId) return { state: 'left' }
  if (!needsSessionCheck(error)) return { state: 'other' }
  if (!keepsAccount(userId)) return { state: 'left' }
  try {
    const current = await reloadSession()
    return { state: current === userId && keepsAccount(userId) ? 'same' : 'left' }
  } catch (cause) {
    if (!keepsAccount(userId)) return { state: 'left' }
    // 확인 요청의 오류 코드를 쓰기 응답으로 해석하지 않는다.
    return { state: 'failed', error: new Error('세션 확인 실패', { cause }) }
  }
}

export function useServerConnection(noticeId = connectionNoticeId) {
  const { disconnected, reconnecting, writeBlocked, blockWrite } = useEnvironment()
  return {
    writeBlocked,
    disconnected,
    reconnecting,
    describedBy: disconnected ? noticeId : undefined,
    blockWrite: () => blockWrite(noticeId),
    offlineButton: (variant: OfflineButtonVariant = 'default', id = noticeId, className = '') => {
      if (!writeBlocked) return
      return {
        ...(disconnected ? offlineButtonStyle(variant, id, className) : undefined),
        onClick: (event: MouseEvent) => {
          event.preventDefault()
          blockWrite(id)
        },
      }
    },
  }
}
