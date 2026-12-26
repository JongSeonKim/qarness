import { createContext, useContext } from 'react'

import { AccountError, keepsAccount } from '@/api/accounts'
import type { EnvironmentView, SavedProfile } from '@/api/schema.gen'

/** 끊김 안내의 id다. 끊겨서 막은 조작은 `aria-describedby`로 이 안내를 가리킨다. */
export const connectionNoticeId = 'server-connection-notice'

export interface EnvironmentStore {
  /** 이 상태를 읽은 계정이다. 쓰기 뒤에 같은 조회를 다시 읽는다. */
  userId: string
  /** 읽기가 거절됐거나 서버가 상태를 알 수 없다고 답하면 앞서 읽은 값도 내놓지 않는다. */
  view: EnvironmentView | undefined
  error: unknown
  pending: boolean
  /** 서버에 닿지 않거나, 끊긴 뒤 아직 다시 읽지 못했다. */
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
 * 서버는 권한이 없어도, 탭의 계정이 세션과 달라도 FORBIDDEN으로 답한다. 계정이 바뀌었는지 세션을 다시 읽는다.
 * 쓰기를 보낸 `userId`가 이미 이 탭의 계정이 아니면 지금 계정의 세션은 건드리지 않는다.
 */
export function confirmSession(error: unknown, userId: string, reloadSession: () => Promise<unknown>) {
  if (!keepsAccount(userId)) return
  if (error instanceof AccountError && error.code === 'FORBIDDEN') void reloadSession().catch(() => undefined)
}

/** 서버 연결이 끊긴 동안 쓰기를 막을지 판단한다. */
export function useServerConnection() {
  const { disconnected } = useEnvironment()
  return { writeBlocked: disconnected, describedBy: disconnected ? connectionNoticeId : undefined }
}
