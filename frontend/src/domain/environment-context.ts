import { createContext, type MouseEvent, useContext } from 'react'

import { keepsAccount, needsSessionCheck, tabUser } from '@/api/accounts'
import type { EnvironmentView, SavedProfile } from '@/api/schema.gen'

import { offlineButtonStyle, type OfflineButtonVariant } from './offline-button'

/** 끊김 안내의 id다. 끊겨서 막은 조작은 `aria-describedby`로 이 안내를 가리킨다. */
export const connectionNoticeId = 'server-connection-notice'

export interface EnvironmentStore {
  /** 이 상태를 읽은 계정이다. 쓰기 뒤에 같은 조회를 다시 읽는다. */
  userId: string
  /** 읽기가 거절됐거나 서버가 상태를 알 수 없다고 답하면 앞서 읽은 값도 내놓지 않는다. */
  view: EnvironmentView | undefined
  error: unknown
  pending: boolean
  /** 탭 복귀 직후 안내가 없을 때도 재동기화를 마칠 때까지 쓰기를 막는다. */
  writeBlocked: boolean
  blockWrite: (noticeId?: string) => boolean
  /** 화면에 끊김과 재연결을 표시할지다. */
  disconnected: boolean
  reconnecting: boolean
  /** 이 상태를 마지막으로 읽어 온 시각이다. 읽은 적이 없으면 0이다. */
  asOf: number
  /** 끊긴 때 화면에 적용돼 있던 값의 시각이다. 읽은 값이 없었으면 0이다. */
  lostAsOf: number
  retry: () => void
  /** 다른 탭에서 계정이 바뀌었을 수 있다. 세션을 다시 읽어 지금 계정의 ID를 돌려준다. 읽지 못하면 던진다. */
  reloadSession: () => Promise<string | null>
  /** 저장을 보내기 전에 부른다. 돌려받은 함수에 저장한 프로필을 넘기면 `view`가 저장 전 값일 때 그 값을 보인다. */
  beforeSave: () => (saved: SavedProfile) => void
}

export const EnvironmentContext = createContext<EnvironmentStore | null>(null)

/** 상단 칩, 현황, 홈이 함께 읽는 내 PC의 상태다. */
export function useEnvironment() {
  const store = useContext(EnvironmentContext)
  if (!store) throw new Error('EnvironmentProvider 밖에서는 실행 환경을 읽을 수 없습니다.')
  return store
}

/**
 * 권한 거절과 암호 변경 요구는 다른 탭에서 계정이 바뀌어도 올 수 있어 세션을 다시 읽는다.
 * 다른 오류는 화면이 원래대로 처리한다. 확인 실패는 권한 부족으로 단정하지 않고 조회 오류를 돌려준다.
 * 쓰기를 보낸 `userId`가 이미 이 탭의 계정이 아니면 지금 계정의 세션은 건드리지 않는다.
 */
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

/** 서버 연결이 끊긴 동안 쓰기를 막을지 판단한다. */
export function useServerConnection(noticeId = connectionNoticeId) {
  const { disconnected, reconnecting, writeBlocked, blockWrite } = useEnvironment()
  return {
    writeBlocked,
    disconnected,
    reconnecting,
    describedBy: disconnected ? noticeId : undefined,
    blockWrite: () => blockWrite(noticeId),
    /** 조용히 다시 읽을 때는 모양과 설명을 유지하고 클릭만 막는다. */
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
