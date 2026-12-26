import {
  type Query,
  type QueryClient,
  type QueryKey,
  queryOptions,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { toast } from 'sonner'

import { decidesAccess } from '@/api/access-blocked'
import {
  AccountError,
  currentCover,
  hasProtectedInput,
  isAccessDenied,
  isCovered,
  isInputHeld,
  liftCover,
  logout,
  me,
  SessionErrorDuringEdit,
  settleHold,
  tabUser,
} from '@/api/accounts'
import { needsReread } from '@/api/recent-read'
import type { CurrentUser } from '@/api/schema.gen'
import { forgetWorkload } from '@/api/workload'
import { confirmSession } from '@/domain/environment-context'

const sessionKey = ['console-session'] as const
const confirmationKey = [...sessionKey, 'confirm'] as const

export const isSessionKey = (queryKey: QueryKey) => queryKey[0] === sessionKey[0]

type SessionData =
  // 만료 후에도 입력을 보존하려면 같은 계정의 권한을 확인할 때까지 편집 화면을 유지해야 한다.
  | { state: 'full'; user: CurrentUser; ended?: 'expired' | 'confirming' }
  | { state: 'restricted' }
  | { state: 'anonymous' }
  | { state: 'switched' }
  | { state: 'expired' }

export function currentSessionUserId(client: QueryClient) {
  const session = client.getQueryData<SessionData>(sessionKey)
  return session?.state === 'full' && session.ended !== 'expired' ? session.user.id : null
}

// 사이드바의 받은 일 건수는 현재 화면의 접근 권한을 결정하지 않는다.
export const isScreenAccess = (query: Query) => decidesAccess(query) && query.queryKey[0] !== 'inbox'

export function clearAccountCaches(client: QueryClient) {
  // 셸을 다시 열면 아직 닫지 않은 알림도 다시 나타난다.
  toast.dismiss()
  // 호출한 쪽에서 세션 값을 교체하므로 구독 중인 세션 조회는 남겨 둔다.
  client.removeQueries({
    predicate: (query) => query.queryKey[0] !== sessionKey[0] && query.queryKey[0] !== 'public-help',
  })
  client.getMutationCache().clear()
  forgetWorkload(client)
}

const confirmTimeout = 10_000

const accessTimeout = 15_000

async function readSession({ signal, client }: { signal: AbortSignal; client: QueryClient }): Promise<SessionData> {
  const previous = client.getQueryData<SessionData>(sessionKey)
  try {
    const user = await me(signal)
    const same = tabUser() === user.id
    if (!signal.aborted) settleHold(same ? user.id : null)
    const shown = client.getQueryData<SessionData>(sessionKey)
    const covered = same && shown?.state === 'full' && shown.ended && shown.user.id === user.id
    return covered ? { state: 'full', user, ended: 'confirming' } : { state: 'full', user }
  } catch (error) {
    const previousError = client.getQueryState(sessionKey)?.error
    // 서버에서 답을 받지 못한 동안에도 직전의 편집 화면 보호 판단을 유지한다.
    if (previousError instanceof SessionErrorDuringEdit && !(error instanceof AccountError)) throw previousError
    if (error instanceof AccountError) {
      if (error.code === 'SESSION_EXPIRED') {
        if (signal.aborted) throw error
        if (isInputHeld() && previous?.state === 'full') return { ...previous, ended: 'expired' }
        settleHold(null)
        clearAccountCaches(client)
        return { state: previous?.state === 'restricted' || previous?.state === 'expired' ? 'expired' : 'anonymous' }
      }
      if (error.code === 'PASSWORD_CHANGE_REQUIRED') {
        if (!signal.aborted) settleHold(null)
        // 제한 세션 응답에는 계정 ID가 없다. 다른 계정의 로그인이라면 이 탭에서 암호를 바꿀 수 없다.
        if (previous?.state === 'switched') return previous
        return { state: previous?.state === 'expired' ? 'expired' : 'restricted' }
      }
      // 재동기화 중 입력을 원래대로 돌려도 연속된 오류로 편집 화면을 닫지 않는다.
      if (
        error.status >= 500 &&
        previous?.state === 'full' &&
        (hasProtectedInput(previous.user.id) || previousError instanceof SessionErrorDuringEdit)
      ) {
        throw new SessionErrorDuringEdit(error.code, error.retryAfter, error.status, error.answered)
      }
    }
    throw error
  }
}

const sessionQuery = queryOptions<SessionData>({
  queryKey: sessionKey,
  queryFn: (context) => {
    // 창에 돌아오는 등 새 조회가 시작되면 앞선 쓰기 확인이 그 결과를 덮지 않게 한다.
    void context.client.cancelQueries({ queryKey: confirmationKey })
    return readWithTimeout(context)
  },
  retry: false,
  // 화면마다 세션을 구독하므로 전환할 때마다 갱신하면 방금 끝난 조회도 반복된다.
  refetchOnMount: ({ state }) => state.data?.state !== 'full' || !!state.data.ended || needsReread(state),
})

export function recheckSession(client: QueryClient, { cancelRefetch = false } = {}) {
  // 쓰기 앞뒤의 확인이 돌고 있으면 그 답이 세션을 바꾼다. 새로 읽으면 그 확인이 취소된다.
  if (client.isFetching({ queryKey: confirmationKey })) return
  void client.refetchQueries({ queryKey: sessionKey, exact: true }, { cancelRefetch })
}

function readWithTimeout({ signal, client }: { signal: AbortSignal; client: QueryClient }) {
  return readSession({ signal: AbortSignal.any([signal, AbortSignal.timeout(confirmTimeout)]), client })
}

export function useSession(enabled = true) {
  const client = useQueryClient()
  const session = useQuery({ ...sessionQuery, enabled })
  async function readNow() {
    // 진행 중인 조회가 로그인 전 세션을 돌려줄 수 있다.
    await client.cancelQueries({ queryKey: sessionQuery.queryKey })
    await client.fetchQuery({ ...sessionQuery, staleTime: 0 })
  }
  async function refresh() {
    if (isInputHeld()) {
      await client.cancelQueries({ queryKey: sessionQuery.queryKey })
      const shown = client.getQueryData<SessionData>(sessionKey)
      client.setQueryData<SessionData>(sessionKey, (current) =>
        current?.state === 'full' ? { ...current, ended: 'expired' } : current,
      )
      // 세션을 읽고 다시 보낸 조회도 거절됐다. 되풀이하지 않고 다시 로그인하기를 기다린다.
      if (shown?.state === 'full' && shown.ended === 'confirming') return
      // 다른 탭에서 이미 로그인했을 수 있다. 읽지 못하면 화면을 덮은 채 로그인을 기다린다.
      await readNow().catch(() => undefined)
      return
    }
    settleHold(null)
    await client.cancelQueries()
    clearAccountCaches(client)
    await client.resetQueries({ queryKey: sessionQuery.queryKey })
  }
  async function reload() {
    await client.invalidateQueries({ queryKey: sessionQuery.queryKey })
  }
  async function confirmUserId() {
    if (isInputHeld()) return null
    // 다른 계정의 세션을 이미 확인한 뒤에도 탭 ID는 이전 계정일 수 있다.
    if (session.data?.state === 'full' && currentSessionUserId(client) !== session.data.user.id) return null
    // 일반 조회만 취소한다. 같은 계정의 쓰기가 겹치면 진행 중인 확인을 함께 기다린다.
    const userId = tabUser()
    await client.cancelQueries({ queryKey: sessionKey, exact: true })
    if (userId !== tabUser()) return null
    return fetchConfirmation(userId)
  }
  function fetchConfirmation(userId: string | null) {
    // 확인 실패가 사용 중인 세션의 데이터와 오류 상태, 마지막으로 확인한 시각을 바꾸지 않게 한다.
    return client.fetchQuery({
      queryKey: [...confirmationKey, userId],
      staleTime: 0,
      retry: false,
      gcTime: 0,
      networkMode: 'always',
      queryFn: async (context) => {
        const data = await readWithTimeout(context)
        context.signal.throwIfAborted()
        context.client.setQueryData(sessionKey, data)
        return currentSessionUserId(context.client)
      },
    })
  }
  async function end(state: 'anonymous' | 'expired' | 'switched') {
    settleHold(null)
    const cancelled = client.cancelQueries()
    clearAccountCaches(client)
    await cancelled
    client.setQueryData<SessionData>(sessionKey, { state })
  }
  const expire = () => end('expired')
  // 다른 탭의 알림만으로 새 계정의 접근 권한을 판단할 수 없다.
  async function recheckLogin(userId: string) {
    const shown = client.getQueryData<SessionData>(sessionKey)
    const displayed = tabUser() ?? (shown?.state === 'full' ? shown.user.id : null)
    if (displayed && displayed !== userId) {
      await end('switched')
    } else if (shown?.state === 'switched') {
      await end('anonymous')
    } else if (!shown || isCovered()) {
      // 첫 조회와 덮은 화면은 읽지 못했을 때 다시 시도할 수 있어야 한다.
      return readNow().catch(() => undefined)
    } else {
      await client.cancelQueries({ queryKey: sessionKey })
    }
    await fetchConfirmation(tabUser()).catch(() => undefined)
  }
  async function resume(userId: string) {
    if (tabUser() !== userId) {
      settleHold(null)
      return refresh()
    }
    // 로그인하기 전에 읽지 못한 것은 지우고, 이번에도 읽지 못하면 덮은 채 다시 읽게 한다.
    client.setQueryData<SessionData>(sessionKey, (current) => current && { ...current })
    await readNow().catch(() => undefined)
    if (tabUser() !== userId && isInputHeld()) throw new AccountError('SESSION_EXPIRED', 0, 401)
  }
  async function confirmAccess() {
    const cover = currentCover()
    const unread = ({ state }: Query) => state.status === 'success' && state.isInvalidated
    let timedOut = false
    const timer = setTimeout(() => {
      // 다시 만료돼 로그인을 기다리는 조회는 끊지 않는다.
      if (cover !== currentCover()) return
      timedOut = true
      void client.cancelQueries({ predicate: isScreenAccess })
    }, accessTimeout)
    await client.invalidateQueries({ predicate: isScreenAccess }, { cancelRefetch: false })
    // 늦게 온 쓰기 응답 때문에 화면이 조회를 취소하면 성공 상태여도 권한 확인은 끝나지 않았다.
    if (!timedOut)
      await client.refetchQueries(
        { type: 'active', predicate: (query) => isScreenAccess(query) && unread(query) },
        { cancelRefetch: false },
      )
    clearTimeout(timer)
    if (timedOut) return false
    const active = client.getQueryCache().findAll({ type: 'active', predicate: isScreenAccess })
    const projectEditor = active.some((query) => query.queryKey[0] === 'project-detail')
    const failed = active.some((query) => {
      if (query.state.fetchStatus === 'paused' || unread(query)) return true
      if (query.state.status !== 'error' || isAccessDenied(query.state.error)) return false
      // 프로젝트 상세의 카드도 거절 여부까지 확인하되, 조회 실패는 해당 카드에서 알린다.
      const [kind] = query.queryKey
      return !projectEditor || (kind !== 'tc-categories' && kind !== 'user-access' && kind !== 'users')
    })
    if (failed) return false
    // 확인하는 사이 다시 만료됐으면 새 로그인을 기다린다. 이미 걷은 덮개의 표시만 남았으면 마저 지운다.
    if (isCovered() && !liftCover(cover)) return true
    client.setQueryData<SessionData>(sessionKey, (current) =>
      current?.state === 'full' && current.ended === 'confirming' ? { state: 'full', user: current.user } : current,
    )
    return true
  }
  async function readAgain() {
    const current = client.getQueryData<SessionData>(sessionKey)
    if (current?.state === 'full' && current.ended === 'confirming') return confirmAccess()
    await readNow().catch(() => undefined)
    return true
  }
  const discard = () => end('anonymous')
  async function signOut() {
    const userId = tabUser()
    try {
      if (!(await logout())) return
    } catch (error) {
      if (userId) await confirmSession(error, userId, confirmUserId)
      throw error
    }
    await refresh()
  }
  return {
    query: session,
    refresh,
    reload,
    recheckLogin,
    confirmUserId,
    expire,
    resume,
    confirmAccess,
    readAgain,
    discard,
    signOut,
  }
}
