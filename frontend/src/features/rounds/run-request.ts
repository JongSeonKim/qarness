// 일괄 실행 접수를 보내고 결과를 안내로 바꾼다. 화면을 옮겨도 결과를 잃지 않게 계정·회차별로 쿼리 캐시에 둔다.
// 계정이 바뀌면 캐시와 함께 사라진다.
import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { AccountError, keepsAccount, tabUser } from '@/api/accounts'
import { environmentQuery } from '@/api/daemon'
import { refusedResend, requestResult, requestRuns, roundKey, uncertain } from '@/api/rounds'
import type { Batch, BatchResultItem } from '@/api/schema.gen'
import type { EnvironmentLink } from '@/domain/environment'
import { noChange } from '@/domain/round-messages'

import {
  connectionBlock,
  environmentRefusals,
  frozenNotice,
  itemReason,
  profileRefusals,
  type RejectedProfile,
  type SeenProfile,
} from './run-rules'

export interface RunRequest {
  roundId: string
  projectId: string
  key: string
  body: Batch
  tcKeys: Record<string, string>
  profile: RejectedProfile
  accountTargets: string[]
  /** 선택 실행이 접수되면 거절된 것을 빼고 선택을 풀 TC다. 보내지 않은 TC도 든다. */
  release?: string[]
}

export interface RejectedGroup {
  keys: string[]
  text: string
  link: EnvironmentLink | null
  code: string
}

/** 표 위에 사용자가 닫을 때까지 남는 안내다. */
export interface RunNotice {
  title: string
  groups: RejectedGroup[]
}

export interface RunState {
  selected: string[]
  /** 마지막으로 결과를 선택에 반영한 요청의 키다. 바뀌면 범위 선택의 기준을 지운다. */
  settledKey: string | null
  /** 접수 결과를 아직 모르는 요청이다. */
  pending: RunRequest | null
  sending: boolean
  notice: RunNotice | null
}

export type RunOutcome =
  | { kind: 'settled'; items: BatchResultItem[] }
  | { kind: 'unknown' }
  | { kind: 'refused'; code: string; status: number }
  /** 계정이 바뀌었거나 세션이 끝났다. 받은 쪽은 아무것도 읽거나 알리지 않는다. */
  | { kind: 'left' }

const empty: RunState = { selected: [], settledKey: null, pending: null, sending: false, notice: null }
const runKey = (user: string, round: string) => ['run-request', user, round] as const

export function updateRunState(client: QueryClient, user: string, round: string, change: Partial<RunState>) {
  if (!keepsAccount(user)) return
  client.setQueryDefaults(['run-request'], { gcTime: Infinity })
  client.setQueryData<RunState>(runKey(user, round), (current) => ({ ...(current ?? empty), ...change }))
}

export function useRunState(user: string, round: string) {
  const client = useQueryClient()
  const { data } = useQuery<RunState>({
    queryKey: runKey(user, round),
    queryFn: () => client.getQueryData<RunState>(runKey(user, round)) ?? empty,
    enabled: false,
    gcTime: Infinity,
  })
  const state = data ?? empty
  return {
    ...state,
    update: (change: Partial<RunState>) => updateRunState(client, user, round, change),
  }
}

/** 확인 창에서 본 프로필로 새 접수 요청을 만든다. 요청 키와 TC별 키는 여기서 한 번 정한다. */
export function newRunRequest({
  seen,
  items,
  ...request
}: Pick<RunRequest, 'roundId' | 'projectId' | 'tcKeys' | 'accountTargets' | 'release'> & {
  seen: SeenProfile
  items: { tcId: string; expectedAttemptNo: number }[]
}): RunRequest {
  return {
    ...request,
    key: crypto.randomUUID(),
    body: {
      expectedProfiles: { tc: seen.ref },
      items: items.map(({ tcId, expectedAttemptNo }) => ({ tcId, itemKey: crypto.randomUUID(), expectedAttemptNo })),
    },
    profile: seen.rejected,
  }
}

function settled(items: BatchResultItem[]) {
  return items.every((item) => item.state !== 'pending')
}

/** 남아 있는 결과만 돌려준다. 읽지 못하거나 미결이 있으면 결과를 모르는 것이다. */
async function recorded(key: string) {
  try {
    const result = await requestResult(key)
    return settled(result.items) ? result.items : null
  } catch {
    return null
  }
}

/**
 * 요청을 보낸다. `resend`는 결과를 모르는 요청을 같은 키와 본문으로 다시 보내는 것이다.
 * 결과를 모르면 처리한 결과를 한 번 묻고, 그래도 모르면 `pending`에 남긴다. 새 키로는 다시 보내지 않는다.
 */
export async function sendRun(
  client: QueryClient,
  user: string,
  request: RunRequest,
  reloadSession: () => Promise<string | null>,
  resend = false,
): Promise<RunOutcome> {
  const set = (change: Partial<RunState>) => updateRunState(client, user, request.roundId, change)
  const reread = () => void client.invalidateQueries({ queryKey: roundKey(user, request.projectId) })
  set({ pending: request, sending: true, notice: null })
  let outcome: RunOutcome
  try {
    const { items } = await requestRuns(request.roundId, request.body, request.key)
    outcome = settled(items) ? { kind: 'settled', items } : { kind: 'unknown' }
  } catch (error) {
    // 서버는 권한이 없어도, 탭의 계정이 세션과 달라도 FORBIDDEN으로 답한다. 무엇을 읽기 전에 세션부터 확인한다.
    const forbidden = error instanceof AccountError && error.code === 'FORBIDDEN'
    const current = forbidden ? await reloadSession().catch(() => undefined) : user
    // 캐시와 화면은 앱이 치우므로 진행 중 표시도 되돌리지 않는다.
    if (current !== undefined && current !== user) return { kind: 'left' }
    // 다시 보낸 요청이 로그인·권한·빈도로 거절되면 처음 요청이 어떻게 됐는지는 여전히 모른다.
    const stillUnknown = uncertain(error) || (resend && refusedResend(error))
    if (stillUnknown) {
      const items = tabUser() === user ? await recorded(request.key) : null
      outcome = items ? { kind: 'settled', items } : { kind: 'unknown' }
    } else {
      // 세션을 다시 읽지 못했으면 권한 때문인지 알 수 없어 일반 실패로 알린다.
      const refusal = current === undefined ? new AccountError('UNAVAILABLE', 0) : (error as AccountError)
      outcome = { kind: 'refused', code: refusal.code, status: refusal.status }
    }
  }
  set({ pending: outcome.kind === 'unknown' ? request : null, sending: false })
  reread()
  if (outcome.kind === 'refused' && profileRefusals.has(outcome.code)) rereadEnvironment(client, user)
  return outcome
}

export function rereadEnvironment(client: QueryClient, user: string) {
  if (tabUser() === user) void client.invalidateQueries({ queryKey: environmentQuery(user).queryKey })
}

/** 거절을 받은 뒤의 PC 상태다. 읽지 못하면 없다. */
export async function freshEnvironment(client: QueryClient, user: string) {
  try {
    return await client.fetchQuery({ ...environmentQuery(user), staleTime: 0 })
  } catch {
    return undefined
  }
}

/** 지금 선택에 `ids`를 더한다. 거절된 TC는 선택해 둔다. */
function keptSelection(client: QueryClient, user: string, round: string, ids: string[]) {
  const current = client.getQueryData<RunState>(runKey(user, round))?.selected ?? []
  return [...new Set([...current, ...ids])]
}

/** 접수한 TC와 `release`는 선택에서 빼고, 추가하지 못한 TC는 선택해 둔 채 사유를 안내한다. */
export async function presentResult(client: QueryClient, user: string, request: RunRequest, items: BatchResultItem[]) {
  const accepted = items.filter((item) => item.state === 'accepted')
  const rejected = items.filter((item) => item.state === 'rejected')
  const dropped = new Set([...(request.release ?? []), ...accepted.map((item) => item.tcId)])
  for (const item of rejected) dropped.delete(item.tcId)
  const selected = keptSelection(
    client,
    user,
    request.roundId,
    rejected.map((item) => item.tcId),
  ).filter((id) => !dropped.has(id))
  if (!rejected.length) {
    updateRunState(client, user, request.roundId, { selected, notice: null, settledKey: request.key })
    if (tabUser() === user) toast(`실행 ${accepted.length}건을 대기열에 추가했습니다.`)
    return
  }
  const view = rejected.some((item) => environmentRefusals.has(item.error!.code))
    ? await freshEnvironment(client, user)
    : undefined
  const current = view ? connectionBlock(view) : null
  const groups: RejectedGroup[] = []
  for (const item of rejected) {
    const code = item.error!.code
    const reason = itemReason(code, request.profile, request.accountTargets, current)
    const key = request.tcKeys[item.tcId] ?? item.tcId
    const group = groups.find((other) => other.text === reason.text)
    if (group) group.keys.push(key)
    else groups.push({ keys: [key], text: reason.text, link: reason.link, code })
  }
  const title = accepted.length
    ? `실행 ${accepted.length}건을 대기열에 추가했습니다. ${rejected.length}건은 추가하지 못했습니다.`
    : `실행 ${rejected.length}건을 대기열에 추가하지 못했습니다.`
  updateRunState(client, user, request.roundId, { selected, notice: { title, groups }, settledKey: request.key })
}

/** 확인 창 없이 결과를 받은 요청의 거절이다. 회차는 그대로 두고 표 위에서 알린다. */
function presentRefusal(client: QueryClient, user: string, request: RunRequest, code: string) {
  const title =
    code === 'PROFILE_CHANGED' || code === 'PROFILE_REQUIRED'
      ? '그사이 프로필이나 모델이 바뀌었습니다. 확인하고 다시 실행하세요.'
      : code === 'PROFILE_UNAVAILABLE'
        ? '이 회차에서 고른 프로필이 삭제됐습니다. 「내 회차 프로필」을 확인한 뒤 다시 실행하세요.'
        : code === 'ROUND_FROZEN'
          ? frozenNotice
          : code === 'FORBIDDEN'
            ? `실행하지 않았습니다. ${noChange}`
            : '실행하지 못했습니다. 다시 시도하세요.'
  updateRunState(client, user, request.roundId, {
    selected: keptSelection(
      client,
      user,
      request.roundId,
      request.body.items.map((item) => item.tcId),
    ),
    notice: { title, groups: [] },
    settledKey: request.key,
  })
}

/** 확인 창이 아닌 곳에서 보낸 요청의 결과를 알린다. */
export async function sendAndPresent(
  client: QueryClient,
  user: string,
  request: RunRequest,
  reloadSession: () => Promise<string | null>,
  resend = false,
): Promise<BatchResultItem[] | undefined> {
  // 화면이 다시 그려지기 전의 두 번째 누름은 캐시의 값으로 거른다.
  if (resend && client.getQueryData<RunState>(runKey(user, request.roundId))?.sending) return undefined
  const outcome = await sendRun(client, user, request, reloadSession, resend)
  if (outcome.kind === 'settled') {
    await presentResult(client, user, request, outcome.items)
    return outcome.items.filter((item) => item.state === 'accepted')
  }
  if (outcome.kind === 'refused') presentRefusal(client, user, request, outcome.code)
  return undefined
}
